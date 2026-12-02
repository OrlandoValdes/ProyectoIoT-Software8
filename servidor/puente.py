# puente.py - Recibe los mensajes MQTT del ESP32 y los guarda en PostgreSQL.
# Mapeo: telemetria -> lecturas | alarmas -> eventos | buffer -> lecturas/eventos
#        estado -> dispositivos.estado/ultima_conexion | dashboard -> comandos

import json
import threading
from collections import deque
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import psycopg

NIVELES = ("normal", "aviso", "alerta", "critico")
PUNTOS_GRAFICO = 150            # 150 lecturas x 2 s = 5 minutos


def _ahora():
    return datetime.now(timezone.utc)


def _fecha(ts):
    """Timestamp ISO del ESP32 (UTC) o None si el ESP32 no tenía hora NTP."""
    if not ts:
        return _ahora()
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return _ahora()


def _db(valor):
    return max(0.0, min(140.0, round(float(valor), 1)))


class Puente:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.dispositivos = {}          # device_id -> estado en vivo
        self.inicio_episodio = {}       # device_id -> fecha del primer evento sin normalizar
        self.mqtt_conectado = False
        self.bd = None
        self.cliente = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                   client_id="servidor_dashboard")
        if cfg["MQTT_USER"]:
            self.cliente.username_pw_set(cfg["MQTT_USER"], cfg["MQTT_PASS"])
        self.cliente.on_connect = self._al_conectar
        self.cliente.on_disconnect = self._al_desconectar
        self.cliente.on_message = self._al_mensaje
        self.cliente.reconnect_delay_set(1, 10)

    # ---------- base de datos ----------
    def _sql(self, consulta, params=(), uno=False):
        """Ejecuta en la conexión del hilo MQTT; reconecta si se cayó."""
        for intento in (1, 2):
            try:
                if self.bd is None or self.bd.closed:
                    self.bd = psycopg.connect(self.cfg["DB_DSN"], autocommit=True)
                with self.bd.cursor() as cur:
                    cur.execute(consulta, params)
                    if cur.description:
                        return cur.fetchone() if uno else cur.fetchall()
                    return None
            except psycopg.OperationalError:
                self.bd = None
                if intento == 2:
                    raise

    # ---------- estado en vivo ----------
    def _disp(self, device_id):
        d = self.dispositivos.get(device_id)
        if d is None:
            d = {"id": device_id, "estado": "offline", "ip_local": None,
                 "ultima_conexion": None, "telemetria": None, "recibido": None,
                 "estado_alarma": "normal", "confirmada": False,
                 "historial": deque(maxlen=PUNTOS_GRAFICO), "prefijo": None}
            self.dispositivos[device_id] = d
        return d

    def cargar_historial(self):
        """Al arrancar, rellena el gráfico con las últimas lecturas guardadas."""
        try:
            filas = self._sql(
                "SELECT dispositivo_id, fecha_hora, db_promedio, db_maximo FROM ("
                " SELECT * FROM lecturas ORDER BY fecha_hora DESC LIMIT %s) x "
                "ORDER BY fecha_hora", (PUNTOS_GRAFICO,))
            disp = self._sql("SELECT id, estado, ultima_conexion FROM dispositivos")
        except Exception as e:
            print("[bd] no se pudo cargar el historial:", e)
            return
        with self.lock:
            for i, estado, ultima in disp:
                d = self._disp(i)
                d["ultima_conexion"] = ultima.isoformat() if ultima else None
            for i, f, prom, mx in filas:
                self._disp(i)["historial"].append(
                    (f.isoformat(), float(prom), float(mx)))

    def instantanea(self):
        """Copia del estado en vivo para la API del dashboard."""
        with self.lock:
            out = []
            for d in self.dispositivos.values():
                c = {k: v for k, v in d.items() if k not in ("historial", "prefijo")}
                c["historial"] = list(d["historial"])
                out.append(c)
            return {"mqtt_conectado": self.mqtt_conectado, "dispositivos": out}

    def prefijo(self, device_id):
        with self.lock:
            d = self.dispositivos.get(device_id)
            return (d and d["prefijo"]) or self.cfg["TOPICO_BASE"]

    # ---------- MQTT ----------
    def iniciar(self):
        self.cargar_historial()
        self.cliente.connect_async(self.cfg["MQTT_HOST"], int(self.cfg["MQTT_PORT"]),
                                   keepalive=30)
        self.cliente.loop_start()

    def detener(self):
        self.cliente.loop_stop()
        self.cliente.disconnect()

    def _al_conectar(self, cliente, userdata, flags, rc, props=None):
        if rc != 0:
            print("[mqtt] conexión rechazada:", rc)
            return
        self.mqtt_conectado = True
        raiz = self.cfg["TOPICO_RAIZ"]
        for canal, qos in (("telemetria", 0), ("alarmas", 1), ("buffer", 1), ("estado", 1)):
            cliente.subscribe("%s/+/+/%s" % (raiz, canal), qos)
        print("[mqtt] conectado, escuchando %s/+/+/#" % raiz)

    def _al_desconectar(self, cliente, userdata, flags, rc, props=None):
        self.mqtt_conectado = False
        print("[mqtt] desconectado:", rc)

    def _al_mensaje(self, cliente, userdata, msg):
        try:
            datos = json.loads(msg.payload)
            prefijo, canal = msg.topic.rsplit("/", 1)
            device_id = datos.get("device_id") or prefijo.rsplit("/", 1)[-1]
            with self.lock:
                self._disp(device_id)["prefijo"] = prefijo
            ubicacion = prefijo.split("/")[1] if prefijo.count("/") >= 2 else "-"
            self._asegurar_dispositivo(device_id, ubicacion)
            if canal == "telemetria":
                self._telemetria(device_id, datos)
            elif canal == "alarmas":
                # el mensaje retenido es el último estado conocido: no se vuelve a guardar
                self._alarma(device_id, datos, guardar=not msg.retain)
            elif canal == "estado":
                self._estado(device_id, datos)
            elif canal == "buffer":
                self._buffer(device_id, datos)
        except Exception as e:
            print("[mqtt] mensaje ignorado en %s: %s" % (msg.topic, e))

    # ---------- manejo por canal ----------
    def _asegurar_dispositivo(self, device_id, ubicacion):
        self._sql("INSERT INTO dispositivos (id, ubicacion) VALUES (%s, %s) "
                  "ON CONFLICT (id) DO NOTHING", (device_id, ubicacion))

    def _guardar_lectura(self, device_id, t, guardar_vivo=True):
        fecha = _fecha(t.get("timestamp"))
        prom = _db(t["db_promedio"])
        mx = max(prom, _db(t.get("db_maximo", prom)))
        nivel = t.get("estado_alarma") if t.get("estado_alarma") in NIVELES else "normal"
        self._sql("INSERT INTO lecturas (dispositivo_id, fecha_hora, db_promedio, db_maximo,"
                  " voz_detectada, estado_alarma) VALUES (%s,%s,%s,%s,%s,%s)",
                  (device_id, fecha, prom, mx, bool(t.get("voz_detectada")), nivel))
        return fecha, prom, mx

    def _telemetria(self, device_id, t):
        fecha, prom, mx = self._guardar_lectura(device_id, t)
        modo = t.get("modo") if t.get("modo") in ("clase", "examen") else None
        self._sql("UPDATE dispositivos SET estado='online', ultima_conexion=now()"
                  + (", modo=%s" if modo else "") + " WHERE id=%s",
                  ((modo, device_id) if modo else (device_id,)))
        with self.lock:
            d = self._disp(device_id)
            d["telemetria"] = t
            d["recibido"] = _ahora().isoformat()
            d["estado"] = "online"
            d["ultima_conexion"] = d["recibido"]
            d["estado_alarma"] = t.get("estado_alarma", d["estado_alarma"])
            if "confirmada" in t:
                d["confirmada"] = bool(t["confirmada"])
            d["historial"].append((fecha.isoformat(), prom, mx))

    def _alarma(self, device_id, ev, guardar=True, vivo=True):
        tipo = ev.get("tipo_evento")
        nivel = ev.get("estado_alarma")
        if vivo:    # los registros del buffer son del pasado: no cambian el estado en vivo
            with self.lock:
                d = self._disp(device_id)
                if nivel in NIVELES:
                    d["estado_alarma"] = nivel
                d["confirmada"] = bool(ev.get("confirmada"))
        if not guardar:
            return
        fecha = _fecha(ev.get("timestamp"))
        if tipo in ("alarma", "escalada") and nivel in NIVELES[1:]:
            self.inicio_episodio.setdefault(device_id, fecha)
            modo = ev.get("modo") if ev.get("modo") in ("clase", "examen") else "clase"
            self._sql("INSERT INTO eventos (dispositivo_id, fecha_hora, nivel, db, modo)"
                      " VALUES (%s,%s,%s,%s,%s)",
                      (device_id, fecha, nivel, _db(ev.get("db", 0)), modo))
        elif tipo == "confirmada":
            origen = ev.get("confirmada_por") if ev.get("confirmada_por") in ("boton", "dashboard") else "boton"
            desde = self.inicio_episodio.get(device_id)
            if desde:   # confirma todos los eventos del episodio actual (aviso + escalada)
                self._sql("UPDATE eventos SET confirmada=TRUE, confirmada_por=%s "
                          "WHERE dispositivo_id=%s AND NOT confirmada AND fecha_hora >= %s",
                          (origen, device_id, desde))
            else:       # servidor reiniciado: confirma el último pendiente
                self._sql("UPDATE eventos SET confirmada=TRUE, confirmada_por=%s WHERE id = ("
                          " SELECT id FROM eventos WHERE dispositivo_id=%s AND NOT confirmada"
                          " ORDER BY fecha_hora DESC LIMIT 1)", (origen, device_id))
        elif tipo == "normalizado":
            # 'normal' no es un nivel válido en la tabla eventos: solo cierra el episodio
            self.inicio_episodio.pop(device_id, None)

    def _estado(self, device_id, e):
        estado = "online" if e.get("estado") == "online" else "offline"
        if estado == "online":
            self._sql("UPDATE dispositivos SET estado='online', ultima_conexion=now() WHERE id=%s",
                      (device_id,))
        else:
            self._sql("UPDATE dispositivos SET estado='offline' WHERE id=%s", (device_id,))
        with self.lock:
            d = self._disp(device_id)
            d["estado"] = estado
            if e.get("ip_local"):
                d["ip_local"] = e["ip_local"]
            if estado == "online":
                d["ultima_conexion"] = _ahora().isoformat()

    def _buffer(self, device_id, paquete):
        n = 0
        for r in paquete.get("registros", []):
            canal = r.get("canal")
            if canal == "telemetria" and "db_promedio" in r:
                fecha, prom, mx = self._guardar_lectura(device_id, r)
                n += 1
            elif canal == "alarmas":
                self._alarma(device_id, r, vivo=False)
                n += 1
        print("[buffer] %s: %d registros sincronizados" % (device_id, n))

    # ---------- comandos desde el dashboard ----------
    def publicar_comando(self, device_id, cuerpo):
        topico = self.prefijo(device_id) + "/comandos"
        info = self.cliente.publish(topico, json.dumps(cuerpo), qos=1)
        return info.rc == mqtt.MQTT_ERR_SUCCESS
