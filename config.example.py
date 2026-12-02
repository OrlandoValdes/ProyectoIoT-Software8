# config.py - Credenciales y parámetros del dispositivo.
# Este archivo NO se sube al repositorio (agregarlo a .gitignore).

# ---------- Red ----------
RED_ACTIVA = True             # False = funciona solo local (sin Wi-Fi ni MQTT)
WIFI_SSID = "TU_RED_WIFI"
WIFI_PASS = "TU_CLAVE_WIFI"

MQTT_HOST = "192.168.1.X"        # IP de la PC con Mosquitto
MQTT_PORT = 1883
MQTT_USER = "esp32_01"
MQTT_PASS = "CLAVE_MQTT_ESP32"

DEVICE_ID = "esp32_01"
TOPICO_BASE = "utp/aula3-201/" + DEVICE_ID   # institucion/ubicacion/dispositivo

# ---------- Pines (nombres de la placa) ----------
PIN_MIC_SCK = 32   # D32
PIN_MIC_WS = 33    # D33
PIN_MIC_SD = 34    # D34
PIN_LED_VERDE = 25     # D25
PIN_LED_AMARILLO = 26  # D26
PIN_LED_ROJO = 27      # D27
PIN_BUZZER = 14    # D14
PIN_BOTON = 13     # D13
PIN_OLED_SDA = 21  # D21
PIN_OLED_SCL = 22  # D22

# ---------- Audio ----------
FREC_MUESTREO = 16000     # Hz
VENTANA_S = 0.5           # duración de cada ventana de análisis
CALIBRACION_DB = -10.0      # ajuste fino comparando con un sonómetro o app de celular

# Detección de voz: energía + tasa de cruces por cero (cruces por muestra)
VOZ_DB_MIN = 50.0
VOZ_ZCR_MIN = 0.02
VOZ_ZCR_MAX = 0.25

# ---------- Alarmas ----------
MODOS = {
    "clase":  {"aviso": 60, "alerta": 70, "critico": 80},
    "examen": {"aviso": 45, "alerta": 55, "critico": 65},
}
MODO_INICIAL = "clase"
HISTERESIS_DB = 3
SOSTENIDO_S = 3
ENFRIAMIENTO_S = 10
ESCALAR_S = 15

# ---------- Telemetría ----------
TELEMETRIA_S = 2          # cada cuántos segundos se envía una lectura
BUFFER_MAX = 200          # máximo de registros guardados sin conexión
