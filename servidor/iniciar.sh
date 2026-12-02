#!/usr/bin/env bash
# Inicia el broker Mosquitto y el servidor del dashboard. Ctrl+C detiene ambos.
set -euo pipefail
cd "$(dirname "$0")"
[ -f mosquitto/passwd ] || ./configurar_mqtt.sh
mosquitto -c mosquitto/mosquitto.conf &
BROKER=$!
trap 'kill $BROKER 2>/dev/null' EXIT
sleep 1
.venv/bin/python app.py
