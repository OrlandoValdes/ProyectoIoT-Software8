# app.py - Servidor local: puente MQTT -> PostgreSQL + dashboard web con login.
# Uso:  .venv/bin/python app.py      (configuración en .env, ver .env.example)

import csv
import io
import math
import os
import secrets
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from functools import wraps

from dotenv import load_dotenv
from flask import (Flask, Response, jsonify, redirect, render_template, request,
                   session, url_for)

load_dotenv()
DEMO_MODE = os.getenv("DEMO_MODE", "").lower() in ("1", "true", "yes", "si")
if not DEMO_MODE:
    import psycopg
    from puente import Puente

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

CFG = {
    "MQTT_HOST": os.getenv("MQTT_HOST", "127.0.0.1"),
    "MQTT_PORT": os.getenv("MQTT_PORT", "1883"),
    "MQTT_USER": os.getenv("MQTT_USER", ""),
    "MQTT_PASS": os.getenv("MQTT_PASS", ""),
    "TOPICO_RAIZ": os.getenv("TOPICO_RAIZ", "utp"),
    "TOPICO_BASE": os.getenv("TOPICO_BASE", "utp/aula3-201/esp32_01"),
    "DB_DSN": os.getenv("DB_DSN", "dbname=monitoreo_acustico user=postgres"),
}


class Simulador:
    """Genera telemetría local para usar el dashboard sin ESP32, MQTT ni PostgreSQL."""

    niveles = ("normal", "aviso", "alerta", "critico")

    def __init__(self):
        self.lock = threading.Lock()
        self.detener_evento = threading.Event()
        self.hilo = None
        self.device_id = "esp32_01"
        self.ubicacion = "Aula 3-201 (simulada)"
        self.nivel_db = 35.0
        self.modo = "clase"
        self.umbrales = {
            "clase": {"aviso": 60.0, "alerta": 70.0, "critico": 80.0},
            "examen": {"aviso": 45.0, "alerta": 55.0, "critico": 65.0},
        }
        self.histeresis = 3.0
        self.sostenido = 3.0
        self.enfriamiento = 10.0
        self.armado = True
        self.confirmada = False
        self.nivel = 0
        self.escalada = False
        self.candidato = 0
        self.t_candidato = None
        self.t_ultima_alarma = -10.0
        self.t_alarma = 0.0
        self.inicio = time.monotonic()
        self.historial = deque(maxlen=150)
        self.lecturas = deque(maxlen=10000)
        self.eventos = []
        self.comando_id = 0
        self.telemetria = {}
        self.recibido = None
        self._actualizar()

    def iniciar(self):
        self.hilo = threading.Thread(target=self._ejecutar, daemon=True)
        self.hilo.start()

    def detener(self):
        self.detener_evento.set()
        if self.hilo:
            self.hilo.join(timeout=2)

    def _ejecutar(self):
        while not self.detener_evento.wait(1):
            with self.lock:
                self._actualizar()

    def _crear_evento(self, tipo, db, ahora):
        self.eventos.append({
            "fecha_hora": ahora,
            "ubicacion": self.ubicacion,
            "nivel": self.niveles[self.nivel],
            "db": round(db, 1),
            "modo": self.modo,
            "confirmada": self.confirmada,
            "confirmada_por": None,
            "_tipo": tipo,
        })
        if len(self.eventos) > 500:
            del self.eventos[:-500]

    def _actualizar(self):
        instante = time.monotonic()
        ahora = datetime.now(timezone.utc).isoformat()
        db = max(30.0, min(100.0,
                           self.nivel_db + math.sin(instante * 1.7) * 0.6))
        maximo = min(110.0, db + 1.5 + abs(math.sin(instante * 0.8)) * 2.0)
        voz = db >= 50.0
        evento = None

        if not self.armado:
            self.nivel, self.t_candidato = 0, None
        else:
            umbrales = self.umbrales[self.modo]
            objetivo = 0
            for indice, nombre in enumerate(self.niveles[1:], 1):
                limite = umbrales[nombre]
                if self.nivel >= indice:
                    limite -= self.histeresis
                if db >= limite:
                    objetivo = indice
            if objetivo > self.nivel:
                if objetivo != self.candidato or self.t_candidato is None:
                    self.candidato, self.t_candidato = objetivo, instante
                elif (instante - self.t_candidato >= self.sostenido and
                      instante - self.t_ultima_alarma >= self.enfriamiento):
                    self.nivel = objetivo
                    self.confirmada = False
                    self.escalada = False
                    self.t_alarma = self.t_ultima_alarma = instante
                    self.t_candidato = None
                    evento = "alarma"
            else:
                self.t_candidato = None
                if objetivo < self.nivel and (
                        not self.escalada or self.confirmada or objetivo == 0):
                    self.nivel = objetivo
                    self.escalada = False
                    if objetivo == 0:
                        self.confirmada = False
                        evento = "normalizado"
            if (0 < self.nivel < 3 and not self.confirmada and
                    instante - self.t_alarma >= 15):
                self.nivel = 3
                self.t_alarma = instante
                self.escalada = True
                evento = "escalada"

        if evento in ("alarma", "escalada"):
            self._crear_evento(evento, db, ahora)
        elif evento == "normalizado":
            pass

        self.recibido = ahora
        self.telemetria = {
            "device_id": self.device_id,
            "timestamp": ahora,
            "db_promedio": round(db, 1),
            "db_maximo": round(max(db, maximo), 1),
            "voz_detectada": voz,
            "estado_alarma": self.niveles[self.nivel],
            "modo": self.modo,
            "uptime_s": int(instante - self.inicio),
            "mem_libre": None,
            "rssi": None,
            "armado": self.armado,
            "confirmada": self.confirmada,
        }
        self.historial.append((ahora, self.telemetria["db_promedio"],
                               self.telemetria["db_maximo"]))
        self.lecturas.append((ahora, self.device_id, self.telemetria["db_promedio"],
                              self.telemetria["db_maximo"], voz,
                              self.niveles[self.nivel]))
        for evento_guardado in self.eventos:
            if not evento_guardado["confirmada"]:
                evento_guardado["confirmada"] = self.confirmada
                if self.confirmada:
                    evento_guardado["confirmada_por"] = "dashboard"

    def instantanea(self):
        with self.lock:
            return {
                "mqtt_conectado": False,
                "modo_demo": True,
                "dispositivos": [{
                    "id": self.device_id,
                    "ubicacion": self.ubicacion,
                    "estado": "online",
                    "ip_local": "local",
                    "ultima_conexion": self.recibido,
                    "telemetria": dict(self.telemetria),
                    "recibido": self.recibido,
                    "estado_alarma": self.niveles[self.nivel],
                    "confirmada": self.confirmada,
                    "historial": list(self.historial),
                    "modo_bd": self.modo,
                    "ultimos_comandos": {},
                }],
            }

    def eventos_recientes(self, limite):
        with self.lock:
            return [{k: v for k, v in evento.items() if not k.startswith("_")}
                    for evento in reversed(self.eventos[-limite:])]

    def cambiar_nivel(self, valor):
        with self.lock:
            self.nivel_db = valor

    def ejecutar_comando(self, tipo, parametros):
        with self.lock:
            if tipo == "cambiar_modo":
                self.modo = parametros["modo_operacion"]
            elif tipo == "cambiar_umbral":
                self.modo = parametros["modo_operacion"]
                self.umbrales[self.modo].update(parametros["umbrales_db"])
                self.histeresis = parametros.get("histeresis_db", self.histeresis)
                self.sostenido = parametros.get("tiempo_sostenido_seg", self.sostenido)
                self.enfriamiento = parametros.get(
                    "tiempo_enfriamiento_seg", self.enfriamiento)
            elif tipo in ("armar", "desarmar"):
                self.armado = tipo == "armar"
                if not self.armado:
                    self.nivel, self.confirmada = 0, False
            elif tipo in ("confirmar", "silenciar"):
                if self.nivel > 0:
                    self.confirmada = True
                    for evento in self.eventos:
                        if not evento["confirmada"]:
                            evento["confirmada"] = True
                            evento["confirmada_por"] = "dashboard"
            self._actualizar()
            self.comando_id += 1
            return "demo_%04d" % self.comando_id

    def csv_datos(self, tabla, desde, hasta):
        with self.lock:
            if tabla == "lecturas":
                return (["fecha_hora", "dispositivo_id", "db_promedio", "db_maximo",
                         "voz_detectada", "estado_alarma"],
                        [fila for fila in self.lecturas
                         if desde <= fila[0][:10] <= hasta])
            filas = [[e["fecha_hora"], e["ubicacion"], e["nivel"], e["db"],
                      e["modo"], e["confirmada"], e["confirmada_por"]]
                     for e in self.eventos if desde <= e["fecha_hora"][:10] <= hasta]
            return (["fecha_hora", "ubicacion", "nivel", "db", "modo",
                     "confirmada", "confirmada_por"], filas)


app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict")
puente = Simulador() if DEMO_MODE else Puente(CFG)


def bd():
    return psycopg.connect(CFG["DB_DSN"], autocommit=True)


def requiere_login(f):
    @wraps(f)
    def envoltura(*a, **k):
        if "usuario_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify(error="sesión expirada"), 401
            return redirect(url_for("login"))
        return f(*a, **k)
    return envoltura


# ---------- login ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        usuario = request.form.get("usuario", "").strip()
        clave = request.form.get("clave", "")
        if DEMO_MODE:
            fila = (1, "admin") if usuario == "admin" and clave == "admin123" else None
        else:
            with bd() as c:
                fila = c.execute(
                    "SELECT id, nombre_usuario FROM usuarios WHERE nombre_usuario=%s"
                    " AND contrasena_hash = crypt(%s, contrasena_hash)",
                    (usuario, clave)).fetchone()
        if fila:
            session.clear()
            session["usuario_id"], session["usuario"] = fila
            return redirect(url_for("dashboard"))
        error = "Usuario o contraseña incorrectos"
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------- dashboard ----------
@app.route("/")
@requiere_login
def dashboard():
    return render_template("dashboard.html", usuario=session["usuario"],
                           demo_mode=DEMO_MODE)


@app.route("/api/estado")
@requiere_login
def api_estado():
    datos = puente.instantanea()
    if DEMO_MODE:
        return jsonify(datos)
    with bd() as c:
        disp = {i: (u, m) for i, u, m in c.execute(
            "SELECT id, ubicacion, modo FROM dispositivos")}
        cfg = c.execute(
            "SELECT DISTINCT ON (dispositivo_id, tipo) dispositivo_id, tipo, valor"
            " FROM comandos WHERE tipo IN ('cambiar_modo','cambiar_umbral','armar','desarmar')"
            " ORDER BY dispositivo_id, tipo, fecha_hora DESC").fetchall()
    for d in datos["dispositivos"]:
        d["ubicacion"], d["modo_bd"] = disp.get(d["id"], ("-", None))
        d["ultimos_comandos"] = {t: v for i, t, v in cfg if i == d["id"]}
    return jsonify(datos)


@app.route("/api/eventos")
@requiere_login
def api_eventos():
    limite = min(int(request.args.get("limite", 30)), 500)
    if DEMO_MODE:
        return jsonify(puente.eventos_recientes(limite))
    with bd() as c:
        filas = c.execute(
            "SELECT fecha_hora, ubicacion, nivel, db, modo, confirmada, confirmada_por"
            " FROM v_historial_eventos LIMIT %s", (limite,)).fetchall()
    return jsonify([{
        "fecha_hora": f.isoformat(), "ubicacion": u, "nivel": n, "db": float(d),
        "modo": m, "confirmada": cf, "confirmada_por": cp}
        for f, u, n, d, m, cf, cp in filas])


# ---------- comandos ----------
TIPOS = ("cambiar_modo", "cambiar_umbral", "confirmar", "silenciar", "armar", "desarmar")


@app.route("/api/comando", methods=["POST"])
@requiere_login
def api_comando():
    p = request.get_json(silent=True) or {}
    tipo = p.get("tipo")
    device_id = p.get("dispositivo") or "esp32_01"
    if tipo not in TIPOS:
        return jsonify(error="tipo de comando inválido"), 400

    parametros, valor = {}, None
    try:
        if tipo == "cambiar_modo":
            modo = p["modo"]
            if modo not in ("clase", "examen"):
                raise ValueError("modo inválido")
            parametros, valor = {"modo_operacion": modo}, modo
        elif tipo == "cambiar_umbral":
            modo = p["modo"]
            u = {k: float(p["umbrales"][k]) for k in ("aviso", "alerta", "critico")}
            if modo not in ("clase", "examen"):
                raise ValueError("modo inválido")
            if not (20 <= u["aviso"] < u["alerta"] < u["critico"] <= 130):
                raise ValueError("los umbrales deben cumplir aviso < alerta < crítico (20–130 dB)")
            parametros = {"modo_operacion": modo, "umbrales_db": u}
            for k, campo in (("histeresis", "histeresis_db"),
                             ("sostenido", "tiempo_sostenido_seg"),
                             ("enfriamiento", "tiempo_enfriamiento_seg")):
                if p.get(k) not in (None, ""):
                    parametros[campo] = float(p[k])
            valor = "%s:%g/%g/%g" % (modo, u["aviso"], u["alerta"], u["critico"])
        elif tipo in ("armar", "desarmar"):
            parametros = {"sistema_armado": tipo == "armar"}
        # confirmar y silenciar: en el ESP32 confirmar apaga el buzzer
    except (KeyError, TypeError, ValueError) as e:
        return jsonify(error="datos inválidos: %s" % e), 400

    if DEMO_MODE:
        comando_id = puente.ejecutar_comando(tipo, parametros)
        return jsonify(ok=True, comando={"comando_id": comando_id,
                                         "accion": tipo})

    with bd() as c:
        cmd_id = c.execute(
            "INSERT INTO comandos (dispositivo_id, tipo, valor, usuario_id)"
            " VALUES (%s,%s,%s,%s) RETURNING id",
            (device_id, tipo, valor, session["usuario_id"])).fetchone()[0]

    cuerpo = {"comando_id": "cmd_%04d" % cmd_id,
              "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if tipo in ("confirmar", "silenciar"):
        cuerpo["accion"] = "confirmar"
    else:
        cuerpo["accion"] = "actualizar_configuracion"
        cuerpo["parametros"] = parametros
    enviado = puente.publicar_comando(device_id, cuerpo)
    return jsonify(ok=enviado, comando=cuerpo,
                   aviso=None if enviado else "broker MQTT no disponible: comando guardado pero no enviado")


@app.route("/api/simulacion", methods=["POST"])
@requiere_login
def api_simulacion():
    if not DEMO_MODE:
        return jsonify(error="la simulación está desactivada"), 404
    datos = request.get_json(silent=True) or {}
    try:
        db = float(datos["db"])
        if not 30 <= db <= 100:
            raise ValueError("el nivel debe estar entre 30 y 100 dB")
    except (KeyError, TypeError, ValueError) as e:
        return jsonify(error="nivel inválido: %s" % e), 400
    puente.cambiar_nivel(db)
    return jsonify(ok=True)


# ---------- exportación CSV ----------
@app.route("/exportar/<tabla>.csv")
@requiere_login
def exportar(tabla):
    consultas = {
        "lecturas": ("SELECT fecha_hora, dispositivo_id, db_promedio, db_maximo, voz_detectada,"
                     " estado_alarma FROM lecturas WHERE fecha_hora BETWEEN %s AND %s"
                     " ORDER BY fecha_hora"),
        "eventos": ("SELECT fecha_hora, dispositivo_id, nivel, db, modo, confirmada, confirmada_por"
                    " FROM eventos WHERE fecha_hora BETWEEN %s AND %s ORDER BY fecha_hora"),
    }
    if tabla not in consultas:
        return "tabla no válida", 404
    desde = request.args.get("desde") or "2000-01-01"
    hasta = request.args.get("hasta") or "2100-01-01"
    buf = io.StringIO()
    if DEMO_MODE:
        columnas, filas = puente.csv_datos(tabla, desde, hasta)
        w = csv.writer(buf)
        w.writerow(columnas)
        w.writerows(filas)
    else:
        hasta = hasta + " 23:59:59"
        with bd() as c:
            c.execute("SET TIME ZONE 'America/Panama'")
            cur = c.execute(consultas[tabla], (desde, hasta))
            w = csv.writer(buf)
            w.writerow([col.name for col in cur.description])
            for fila in cur:
                w.writerow([v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else v
                            for v in fila])
    nombre = "%s_%s.csv" % (tabla, datetime.now().strftime("%Y%m%d_%H%M"))
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=" + nombre})


if __name__ == "__main__":
    puente.iniciar()
    host = os.getenv("WEB_HOST", "0.0.0.0")
    puerto = int(os.getenv("WEB_PORT", "5000"))
    print("Dashboard en http://%s:%d" % ("localhost" if host == "0.0.0.0" else host, puerto))
    try:
        app.run(host=host, port=puerto, threaded=True, use_reloader=False)
    finally:
        puente.detener()
