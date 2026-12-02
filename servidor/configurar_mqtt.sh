#!/usr/bin/env bash
# Crea mosquitto/passwd con dos cuentas:
#  - la del servidor (MQTT_USER/MQTT_PASS de servidor/.env)
#  - la del ESP32   (MQTT_USER/MQTT_PASS de ../config.py)
# Las claves no se imprimen. Volver a correrlo si se cambian.
set -euo pipefail
cd "$(dirname "$0")"
command -v mosquitto_passwd >/dev/null || { echo "Falta mosquitto: sudo pacman -S mosquitto"; exit 1; }
leer_env() { grep -E "^$1=" .env | cut -d= -f2-; }
leer_py()  { python3 -c "import ast,sys;m=ast.parse(open('../config.py').read());print(next(ast.literal_eval(n.value) for n in m.body if isinstance(n,ast.Assign) and n.targets[0].id=='$1'))"; }
umask 077
rm -f mosquitto/passwd && touch mosquitto/passwd
mosquitto_passwd -b mosquitto/passwd "$(leer_env MQTT_USER)" "$(leer_env MQTT_PASS)"
mosquitto_passwd -b mosquitto/passwd "$(leer_py MQTT_USER)" "$(leer_py MQTT_PASS)"
echo "Listo: mosquitto/passwd con las cuentas del servidor y del ESP32"
