# red.py - Wi-Fi, MQTT (JSON), reconexión automática y buffer offline.

import gc
import json
import time
import network
import config

try:
    from umqtt.simple import MQTTClient
except ImportError:
    MQTTClient = None
    print("Falta umqtt.simple: instalarlo desde Thonny > Herramientas > Gestionar paquetes")

ARCHIVO_BUFFER = "buffer.json"
REINTENTO_S = 10


def _t(nombre):
    return (config.TOPICO_BASE + "/" + nombre).encode()


class Red:
    def __init__(self, al_recibir_comando):
        self.wlan = network.WLAN(network.STA_IF)
        self.wlan.active(True)
        self.cliente = None
        self.mqtt_ok = False
        self.ultimo_intento = -REINTENTO_S
        self.ultima_conexion = None
        self.al_recibir_comando = al_recibir_comando
        self.reloj_sincronizado = False
        self.n_buffer = None            # líneas en buffer.json (None = sin contar)

    # ---------- estado ----------
    def wifi_ok(self):
        return self.wlan.isconnected()

    def rssi(self):
        try:
            return self.wlan.status("rssi")
        except Exception:
            return None

    def timestamp(self):
        t = time.localtime()
        if not self.reloj_sincronizado:
            return None
        return "%04d-%02d-%02dT%02d:%02d:%02dZ" % t[:6]

    # ---------- conexión ----------
    def mantener(self):
        """Llamar en cada ciclo: reconecta sin bloquear más de unos segundos."""
        ahora = time.time()
        if self.mqtt_ok and self.wifi_ok():
            try:
                self.cliente.check_msg()      # procesa comandos pendientes
            except Exception as e:
                print("MQTT perdido:", e)
                self.mqtt_ok = False
            return
        if ahora - self.ultimo_intento < REINTENTO_S:
            return
        self.ultimo_intento = ahora
        try:
            if not self.wifi_ok():
                print("Conectando Wi-Fi...")
                # llamar connect() con un intento en curso da "Wifi Internal State Error"
                if self.wlan.status() != network.STAT_CONNECTING:
                    try:
                        self.wlan.disconnect()
                    except Exception:
                        pass
                    bssid = self._mejor_ap()
                    if bssid:
                        self.wlan.connect(config.WIFI_SSID, config.WIFI_PASS, bssid=bssid)
                    else:
                        self.wlan.connect(config.WIFI_SSID, config.WIFI_PASS)
                inicio = time.ticks_ms()
                while not self.wifi_ok() and time.ticks_diff(time.ticks_ms(), inicio) < 5000:
                    time.sleep_ms(200)
                if not self.wifi_ok():
                    print("Wi-Fi no disponible")
                    return
                print("Wi-Fi OK:", self.wlan.ifconfig()[0])
                self._sincronizar_reloj()
            self._conectar_mqtt()
        except Exception as e:
            print("Error de red:", e)
            self.mqtt_ok = False

    def _mejor_ap(self):
        """Si varios routers usan el mismo nombre de red (router + repetidor),
        el ESP32 se conecta al primero que encuentra. Se elige el de mejor señal."""
        try:
            aps = [r for r in self.wlan.scan() if r[0] == config.WIFI_SSID.encode()]
            if aps:
                return max(aps, key=lambda r: r[3])[1]
        except Exception as e:
            print("Escaneo Wi-Fi falló:", e)
        return None

    def _sincronizar_reloj(self):
        try:
            import ntptime
            ntptime.settime()            # hora UTC
            self.reloj_sincronizado = True
        except Exception as e:
            print("NTP no disponible:", e)

    def _conectar_mqtt(self):
        if MQTTClient is None:
            return
        self.cliente = MQTTClient(config.DEVICE_ID, config.MQTT_HOST,
                                  port=config.MQTT_PORT,
                                  user=config.MQTT_USER, password=config.MQTT_PASS,
                                  keepalive=30)
        # Last Will: si el ESP32 se desconecta de golpe, el broker publica offline
        self.cliente.set_last_will(_t("estado"),
                                   json.dumps({"device_id": config.DEVICE_ID,
                                               "estado": "offline"}),
                                   retain=True, qos=1)
        self.cliente.set_callback(self._mensaje)
        self.cliente.connect()
        self.cliente.subscribe(_t("comandos"), qos=1)
        self.mqtt_ok = True
        self.ultima_conexion = self.timestamp()
        self.publicar("estado", {"device_id": config.DEVICE_ID, "estado": "online",
                                 "timestamp": self.ultima_conexion,
                                 "ip_local": self.wlan.ifconfig()[0]},
                      retain=True, qos=1, guardar=False)
        print("MQTT conectado")
        self._vaciar_buffer()

    def _mensaje(self, topico, msg):
        try:
            self.al_recibir_comando(json.loads(msg))
        except Exception as e:
            print("Comando inválido:", e)

    # ---------- envío ----------
    def publicar(self, canal, datos, retain=False, qos=0, guardar=True):
        """Publica en JSON. Si no hay conexión, lo guarda en buffer.json."""
        if self.mqtt_ok:
            try:
                msg = datos if isinstance(datos, str) else json.dumps(datos)
                self.cliente.publish(_t(canal), msg, retain, qos)
                return True
            except Exception as e:
                print("Fallo al publicar:", e)
                self.mqtt_ok = False
        if guardar:
            self._guardar(canal, datos)
        return False

    # ---------- buffer offline (buffer.json, una línea JSON por registro) ----------
    # Se trabaja línea por línea: cargar los 200 registros juntos dejaba ~13 KB de
    # RAM libre y el envío por MQTT se quedaba trabado.
    def _contar_buffer(self):
        if self.n_buffer is None:
            self.n_buffer = 0
            try:
                with open(ARCHIVO_BUFFER) as f:
                    for _ in f:
                        self.n_buffer += 1
            except OSError:
                pass
        return self.n_buffer

    def _guardar(self, canal, datos):
        try:
            datos = dict(datos)
            datos["canal"] = canal
            self._contar_buffer()
            with open(ARCHIVO_BUFFER, "a") as f:
                f.write(json.dumps(datos) + "\n")
            self.n_buffer += 1
            if self.n_buffer > config.BUFFER_MAX + 20:   # recorta de a 20, no en cada escritura
                self._conservar_desde(self.n_buffer - config.BUFFER_MAX)
        except Exception as e:
            print("No se pudo guardar en buffer:", e)

    def _conservar_desde(self, saltar):
        """Deja en el buffer solo las líneas a partir de la número 'saltar'."""
        import os
        n = 0
        with open(ARCHIVO_BUFFER) as f, open(ARCHIVO_BUFFER + ".tmp", "w") as g:
            for i, l in enumerate(f):
                if i >= saltar:
                    g.write(l)
                    n += 1
        os.remove(ARCHIVO_BUFFER)
        if n:
            os.rename(ARCHIVO_BUFFER + ".tmp", ARCHIVO_BUFFER)
        else:
            os.remove(ARCHIVO_BUFFER + ".tmp")
        self.n_buffer = n

    def _enviar_lote(self, lote):
        msg = ('{"device_id": "%s", "tipo_paquete": "sincronizacion_offline", '
               '"total_registros": %d, "registros": [%s]}'
               % (config.DEVICE_ID, len(lote), ", ".join(lote)))
        return self.publicar("buffer", msg, qos=1, guardar=False)

    def _vaciar_buffer(self):
        enviados, lote, ok = 0, [], True
        try:
            with open(ARCHIVO_BUFFER) as f:
                for l in f:
                    l = l.strip()
                    if not l:
                        enviados += 1
                        continue
                    lote.append(l)
                    if len(lote) == 20:
                        if not self._enviar_lote(lote):
                            ok = False
                            break
                        enviados += len(lote)
                        lote = []
                        gc.collect()
            if ok and lote:
                ok = self._enviar_lote(lote)
                if ok:
                    enviados += len(lote)
        except OSError:
            return                       # no hay buffer pendiente
        if ok:
            import os
            os.remove(ARCHIVO_BUFFER)
            self.n_buffer = 0
            print("Buffer enviado:", enviados, "registros")
        else:                            # se reintenta en la próxima reconexión
            self._conservar_desde(enviados)
