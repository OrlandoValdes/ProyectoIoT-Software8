# main.py - Sistema IoT de monitoreo acústico (ESP32 + INMP441)
# Archivos necesarios en el ESP32: config.py, audio.py, alarmas.py, red.py,
# ssd1306.py y este main.py.

import gc
import time
import micropython
from machine import Pin, PWM, I2C, Timer
import config
from audio import Microfono
from alarmas import GestorAlarmas

micropython.alloc_emergency_exception_buf(100)

# ---------- Actuadores ----------
led_v = Pin(config.PIN_LED_VERDE, Pin.OUT)
led_a = Pin(config.PIN_LED_AMARILLO, Pin.OUT)
led_r = Pin(config.PIN_LED_ROJO, Pin.OUT)
buzzer = PWM(Pin(config.PIN_BUZZER), freq=2000, duty_u16=0)
boton = Pin(config.PIN_BOTON, Pin.IN, Pin.PULL_UP)

try:
    import ssd1306
    oled = ssd1306.SSD1306_I2C(128, 64, I2C(0, scl=Pin(config.PIN_OLED_SCL),
                                            sda=Pin(config.PIN_OLED_SDA)))
except Exception as e:
    print("OLED no disponible:", e)
    oled = None

# ---------- Estado ----------
alarmas = GestorAlarmas()
historial = []                 # últimas ventanas para el promedio móvil (2 s)
VENTANAS_PROMEDIO = 4
eventos = []                   # últimos eventos (memoria local)
_reloj = {"t": time.ticks_ms(), "s": 0.0}


def segundos():
    """Segundos desde el arranque con resolución de ms. No usa time.time()
    porque la hora salta al sincronizar NTP y además solo tiene resolución de 1 s."""
    ahora = time.ticks_ms()
    _reloj["s"] += time.ticks_diff(ahora, _reloj["t"]) / 1000
    _reloj["t"] = ahora
    return _reloj["s"]
flags = {"boton": False, "telemetria": False}
acum = {"suma": 0.0, "n": 0, "max": 0.0, "voz": 0}
ultimo = {"db": 0.0, "voz": False}


# ---------- Interrupción del botón (con antirrebote) ----------
_ultimo_boton = 0
def _isr_boton(pin):
    global _ultimo_boton
    t = time.ticks_ms()
    if time.ticks_diff(t, _ultimo_boton) > 300:
        _ultimo_boton = t
        flags["boton"] = True
boton.irq(trigger=Pin.IRQ_FALLING, handler=_isr_boton)


# ---------- Temporizador de telemetría ----------
def _isr_timer(t):
    flags["telemetria"] = True
tim_telemetria = Timer(0)        # se guarda la referencia para que el GC no lo libere
tim_telemetria.init(period=config.TELEMETRIA_S * 1000, mode=Timer.PERIODIC,
              callback=_isr_timer)


# ---------- Red (opcional) ----------
def al_recibir_comando(cmd):
    accion = cmd.get("accion")
    p = cmd.get("parametros", {})
    if accion == "confirmar" or p.get("confirmar_alarma"):
        if alarmas.confirmar():
            registrar("confirmada", ultimo["db"], origen="dashboard")
    if p:
        alarmas.aplicar(p)
        print("Configuración actualizada:", alarmas.modo, alarmas.umbrales[alarmas.modo])

red = None
if config.RED_ACTIVA:
    try:
        from red import Red
        red = Red(al_recibir_comando)
    except Exception as e:
        print("Red deshabilitada:", e)


def registrar(tipo, db, origen=None):
    ev = {"device_id": config.DEVICE_ID, "tipo_evento": tipo,
          "estado_alarma": alarmas.nombre_nivel(), "db": round(db, 1),
          "modo": alarmas.modo, "confirmada": alarmas.confirmada,
          "confirmada_por": origen,
          "timestamp": red.timestamp() if red else None}
    eventos.append(ev)
    if len(eventos) > 20:
        eventos.pop(0)
    print("EVENTO:", ev)
    if red:
        red.publicar("alarmas", ev, retain=True, qos=1)


def actualizar_salidas():
    n = alarmas.nivel
    led_v.value(n == 0)
    led_a.value(n in (1, 2))
    led_r.value(n == 3)
    buzzer.duty_u16(32768 if alarmas.debe_sonar() else 0)


def actualizar_oled(db, voz):
    if not oled:
        return
    try:
        oled.fill(0)
        estado_red = "-"
        if red:
            estado_red = "MQTT" if red.mqtt_ok else ("WiFi" if red.wifi_ok() else "OFF")
        oled.text("%s  %s" % (alarmas.modo, estado_red), 0, 0)
        oled.text("dB: %.1f" % db, 0, 16)
        oled.text("Nivel: " + alarmas.nombre_nivel(), 0, 32)
        linea = "Voz" if voz else "Silencio"
        if alarmas.confirmada:
            linea += "  OK"
        if not alarmas.armado:
            linea = "DESARMADO"
        oled.text(linea, 0, 48)
        oled.show()
    except Exception as e:
        print("Error OLED:", e)


def enviar_telemetria():
    if acum["n"] == 0:
        return
    datos = {"device_id": config.DEVICE_ID,
             "timestamp": red.timestamp() if red else None,
             "db_promedio": round(acum["suma"] / acum["n"], 1),
             "db_maximo": round(acum["max"], 1),
             "voz_detectada": acum["voz"] > acum["n"] // 2,
             "estado_alarma": alarmas.nombre_nivel(),
             "modo": alarmas.modo,
             # monitoreo del dispositivo
             "uptime_s": int(segundos()),
             "mem_libre": gc.mem_free(),
             "rssi": red.rssi() if red else None,
             "armado": alarmas.armado,
             "confirmada": alarmas.confirmada}
    acum.update(suma=0.0, n=0, max=0.0, voz=0)
    if red:
        red.publicar("telemetria", datos)
    else:
        print("TELEMETRIA:", datos)


# ---------- Ciclo principal ----------
mic = Microfono()
print("Sistema iniciado en modo", alarmas.modo,
      "- el audio se procesa y se descarta en el ESP32")

while True:
    try:
        lectura = mic.leer_ventana()          # ~0.5 s de audio
    except Exception as e:
        print("Error del micrófono:", e)
        time.sleep(1)
        continue

    try:
        historial.append(lectura["db"])
        if len(historial) > VENTANAS_PROMEDIO:
            historial.pop(0)
        prom = sum(historial) / len(historial)
        ultimo["db"], ultimo["voz"] = prom, lectura["voz"]

        acum["suma"] += lectura["db"]
        acum["n"] += 1
        acum["max"] = max(acum["max"], lectura["db_max"])
        acum["voz"] += 1 if lectura["voz"] else 0

        evento = alarmas.actualizar(prom, segundos())
        if evento:
            registrar(evento, prom)

        if flags["boton"]:
            flags["boton"] = False
            if alarmas.confirmar():
                registrar("confirmada", prom, origen="boton")

        actualizar_salidas()
        actualizar_oled(prom, lectura["voz"])
        print("dB=%.1f prom=%.1f max=%.1f zcr=%.3f voz=%s nivel=%s" % (
            lectura["db"], prom, lectura["db_max"], lectura["zcr"],
            lectura["voz"], alarmas.nombre_nivel()))

        if flags["telemetria"]:
            flags["telemetria"] = False
            enviar_telemetria()

        if red:
            red.mantener()
        gc.collect()
    except Exception as e:
        print("Error en el ciclo:", e)       # el dispositivo no se detiene
