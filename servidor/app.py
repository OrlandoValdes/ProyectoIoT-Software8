# app.py - Servidor local: puente MQTT -> PostgreSQL + dashboard web con login.
# Uso:  .venv/bin/python app.py      (configuración en .env, ver .env.example)

import csv
import io
import os
import secrets
import sys
from datetime import datetime, timezone
from functools import wraps

import psycopg
from dotenv import load_dotenv
from flask import (Flask, Response, jsonify, redirect, render_template, request,
                   session, url_for)

from puente import Puente

sys.stdout.reconfigure(line_buffering=True)     # que los mensajes salgan al instante
load_dotenv()
CFG = {
    "MQTT_HOST": os.getenv("MQTT_HOST", "127.0.0.1"),
    "MQTT_PORT": os.getenv("MQTT_PORT", "1883"),
    "MQTT_USER": os.getenv("MQTT_USER", ""),
    "MQTT_PASS": os.getenv("MQTT_PASS", ""),
    "TOPICO_RAIZ": os.getenv("TOPICO_RAIZ", "utp"),
    "TOPICO_BASE": os.getenv("TOPICO_BASE", "utp/aula3-201/esp32_01"),
    "DB_DSN": os.getenv("DB_DSN", "dbname=monitoreo_acustico user=postgres"),
}

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict")
puente = Puente(CFG)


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
    return render_template("dashboard.html", usuario=session["usuario"])


@app.route("/api/estado")
@requiere_login
def api_estado():
    datos = puente.instantanea()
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
    hasta = (request.args.get("hasta") or "2100-01-01") + " 23:59:59"
    buf = io.StringIO()
    with bd() as c:
        cur = c.execute("SET TIME ZONE 'America/Panama'")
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
