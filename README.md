# Sistema IoT de monitoreo acústico y detección de actividad de voz

Proyecto 1, Desarrollo de Software VIII ("Python para IoT"), Universidad Tecnológica de Panamá, Grupo 5.
Integrantes: AHMED DIAZ (8-974-474), GUSTAVO DOMINGUEZ (20-43-7967), AARON ORTIZ (8-1029-2487), ANDRE REBOULET (8-1026-1624), ORLANDO VALDÉS (8-997-1296) 

Un ESP32 con MicroPython escucha el aula con un micrófono INMP441 conectado por I²S. Calcula el nivel sonoro (dB) y la actividad de voz y, sin depender del servidor, decide si activa alarmas (LEDs, buzzer y OLED). Por Wi‑Fi y MQTT envía solo números y eventos en JSON a un servidor en una PC local. El servidor guarda los datos en PostgreSQL y muestra un dashboard web.

> **Privacidad:** el audio se procesa en el ESP32 y se descarta. Nunca se graba, se guarda ni se envía. Del dispositivo solo salen indicadores numéricos, estados y eventos.

```
ESP32 + INMP441 ──Wi‑Fi/MQTT──► Mosquitto ──► puente.py ──► PostgreSQL
  (dB, voz, alarmas)   ◄── comandos ──┘         app.py (Flask) ──► Dashboard web
```

## Estructura

| Archivo | Dónde va | Función |
|---|---|---|
| `main.py` | ESP32 | Ciclo principal: temporizador de telemetría, botón (IRQ), OLED |
| `audio.py` | ESP32 | Captura I²S y cálculo de RMS, dB, ZCR y detección de voz |
| `alarmas.py` | ESP32 | `GestorAlarmas`: máquina de estados normal → aviso → alerta → crítico |
| `red.py` | ESP32 | Wi‑Fi, MQTT (umqtt.simple), LWT, comandos remotos, buffer offline |
| `ssd1306.py` | ESP32 | Controlador de la OLED (micropython-lib, MIT) |
| `config.example.py` | ESP32 (como `config.py`) | Plantilla de credenciales, pines, umbrales y calibración |
| `prueba.py` | Se ejecuta sin guardarlo | Diagnóstico del micrófono (canales IZQ/DER) |
| `db/monitoreo_acustico.sql` | PC | Esquema PostgreSQL con datos de prueba |
| `servidor/app.py` | PC | Dashboard Flask: login, API, comandos y exportación CSV |
| `servidor/puente.py` | PC | Suscriptor MQTT que guarda en PostgreSQL |
| `servidor/iniciar_demo.bat` | Windows | Arranca una simulación local sin ESP32, MQTT ni PostgreSQL |
| `servidor/iniciar.sh` | PC | Arranca Mosquitto y el dashboard |
| `servidor/configurar_mqtt.sh` | PC | Crea las cuentas de Mosquitto (servidor y ESP32) |
| `servidor/mosquitto/mosquitto.conf` | PC | Broker: puerto 1883, autenticación obligatoria |

## Hardware (pines)

| Componente | Conexión |
|---|---|
| INMP441 | VDD → 3V3, GND → GND, L/R → GND, SCK → D32, WS → D33, SD → D34 |
| LEDs verde / amarillo / rojo | D25 / D26 / D27, cada uno con una resistencia de 220 Ω; cátodos a GND |
| Buzzer | + → D14, − → GND |
| Botón | D13 y GND (usa el pull-up interno) |
| OLED SSD1306 (I²C 0x3C) | VCC → 3V3, GND, SDA → D21, SCL → D22 |

No uses VIN (5 V) para el micrófono ni para la OLED. Revisa que todos los GND compartan el mismo riel de la protoboard.

---

## Demo en Windows sin el dispositivo

Se puede probar el dashboard y las alarmas sin ESP32, micrófono, Mosquitto ni PostgreSQL:

1. Instala Python 3.10 o superior para Windows, marcando la opción de añadir Python al PATH.
2. Ejecuta `servidor\iniciar_demo.bat`. La primera ejecución crea `.venv` e instala las dependencias.
3. Cuando la ventana indique que el dashboard está disponible, abre `http://localhost:5000`.
4. Ingresa con `admin` / `admin123`. En el control **Potenciómetro de ruido simulado**, mueve el nivel sobre los umbrales y mantenlo unos segundos para probar las alarmas. Los botones de confirmar, armar, desarmar y configuración también se aplican localmente.
5. Para detenerlo, pulsa `Ctrl+C` en la ventana del servidor.

El nivel simulado representa dB aproximados y no requiere ni captura audio. Esta demo guarda los datos solo en memoria; al detener el servidor se reinicia. Para conectar un ESP32, utiliza el modo de producción descrito a continuación.

---

## Instalación (una sola vez)

### 1. PC (Linux; los comandos son para Arch/CachyOS)

```bash
sudo pacman -S postgresql mosquitto python uv
# PostgreSQL: si es la primera vez
sudo -u postgres initdb -D /var/lib/postgres/data
sudo systemctl enable --now postgresql

# Base de datos (borra y recrea monitoreo_acustico)
psql -U postgres -f db/monitoreo_acustico.sql

# Entorno de Python del servidor
cd servidor
uv venv .venv && uv pip install -p .venv -r requirements.txt   # o: python -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env    # completar MQTT_PASS y SECRET_KEY
chmod 600 .env
```

Abrir el puerto MQTT a la red local (ajustar la subred):

```bash
sudo ufw allow from 192.168.1.0/24 to any port 1883 proto tcp
# Opcional, para ver el dashboard desde el celular:
sudo ufw allow from 192.168.1.0/24 to any port 5000 proto tcp
```

### 2. ESP32

1. Instala MicroPython en el ESP32 (v1.22 o superior).
2. Copia `config.example.py` como `config.py` y completa los datos de Wi‑Fi, `MQTT_HOST` (la IP de la PC, que se ve con `ip -4 route get 1.1.1.1`) y la clave MQTT del ESP32.
3. Sube los archivos. Cierra Thonny antes de usar `mpremote`:
   ```bash
   pipx install mpremote
   P=/dev/ttyUSB0
   for f in config.py audio.py alarmas.py red.py ssd1306.py main.py; do
     mpremote connect $P fs cp $f :$f
   done
   mpremote connect $P mip install umqtt.simple   # solo si el firmware no lo trae
   mpremote connect $P reset
   ```
   En Arch el usuario debe estar en el grupo `uucp` para acceder a `/dev/ttyUSB0`.

### 3. Cuentas de Mosquitto

```bash
cd servidor && ./configurar_mqtt.sh
```

Crea `mosquitto/passwd` con la cuenta del servidor (tomada de `.env`) y la del ESP32 (tomada de `../config.py`). Vuelve a correrlo cada vez que cambies alguna clave.

---

## Arrancar el sistema

1. **PostgreSQL** arranca solo con la PC (servicio habilitado).
2. **Servidor:** corre `servidor/iniciar.sh` y deja la terminal abierta. El servidor está listo cuando aparecen `[mqtt] conectado` y `Dashboard en http://localhost:5000`.
3. **Dashboard:** abre http://localhost:5000 y entra con `admin` / `admin123` (usuario de prueba, solo para uso local).
4. **ESP32:** conéctalo por USB o a una fuente. `main.py` arranca solo y en unos 10 s el dashboard muestra **"En línea"**.

Para apagar todo, presiona `Ctrl+C` en la terminal del servidor.

Para probar el ESP32 sin red, pon `RED_ACTIVA = False` en `config.py`: la telemetría sale por la consola serie.

## Comunicación MQTT

Base de los tópicos: `utp/aula3-201/esp32_01/…`

| Canal | Dirección | QoS | Contenido |
|---|---|---|---|
| `telemetria` | ESP32 → servidor, cada 2 s | 0 | db_promedio, db_maximo, voz_detectada, estado_alarma, modo, armado, confirmada, uptime_s, mem_libre, rssi |
| `alarmas` | ESP32 → servidor, cuando hay un evento | 1, retain | tipo_evento (alarma/escalada/normalizado/confirmada), estado_alarma, db, modo… |
| `buffer` | ESP32 → servidor, al reconectar | 1 | registros guardados sin conexión, en lotes de 20 |
| `estado` | ESP32 / LWT | 1, retain | online / offline, ip_local |
| `comandos` | servidor → ESP32 | 1 | `actualizar_configuracion` (modo, umbrales, armado, tiempos) o `confirmar` |

Para depurar, escucha todos los tópicos con: `mosquitto_sub -h localhost -t 'utp/#' -v -u servidor -P <clave>`

## Lógica de alarmas

| Nivel | Clase | Examen | Salidas |
|---|---|---|---|
| Aviso | ≥ 60 dB | ≥ 45 dB | LED amarillo |
| Alerta | ≥ 70 dB | ≥ 55 dB | LED amarillo + buzzer |
| Crítico | ≥ 80 dB | ≥ 65 dB | LED rojo + buzzer |

Las alarmas usan el promedio móvil de 2 s, con estas reglas:
- el nivel debe mantenerse **3 s seguidos** antes de activar la alarma;
- para bajar de nivel, el promedio debe quedar 3 dB por debajo del umbral (histéresis);
- pasan al menos 10 s entre activaciones (enfriamiento);
- un aviso o alerta sin confirmar durante 15 s escala a crítico, y el crítico escalado se mantiene hasta que se confirma o el nivel vuelve a normal.

La alarma se confirma con el botón o desde el dashboard.

Calibración actual: `CALIBRACION_DB = -10`. El valor de dB es una estimación, no la medida de un sonómetro calibrado.

---

## Pendiente / por añadir

**Pruebas en el hardware (para la demo):**
- [ ] Un aplauso aislado **no** dispara alarma; ruido sostenido de más de 3 s **sí**.
- [ ] El botón confirma la alarma (aparece "OK" en la OLED y el buzzer se apaga).
- [ ] Sin confirmar, aviso o alerta escala a crítico a los 15 s y se mantiene.
- [ ] Cambio remoto de umbral o de modo desde el dashboard.
- [ ] Desconectar el Wi‑Fi: se llena `buffer.json` y se vacía al reconectar.
- [ ] Ensayar la demo completa (10 min o menos).

**Ajustes:**
- [ ] Ajustar `VOZ_DB_MIN`. Con la calibración en −10, el valor actual de 50 hace que el silencio se acerque al umbral; se propuso subirlo a ~56. Ajustar también `VOZ_ZCR_MIN/MAX` con datos reales.
- [ ] Comparar `CALIBRACION_DB` con una app de sonómetro (silencio de aula ≈ 35–45 dB).
- [ ] Limpiar los datos de prueba de la base antes de la demo: `psql -U postgres -f db/monitoreo_acustico.sql`.
- [ ] Si cambia la red o la IP de la PC, actualizar `WIFI_*` y `MQTT_HOST` en `config.py` y volver a subirlo.

**Documentación (actualizar el informe y el Canva):**
- [ ] La telemetría ahora incluye los campos `armado` y `confirmada`.
- [ ] El tiempo sostenido exige medición continua: si el ciclo se bloquea más de 1,5 s (por ejemplo, al reconectar el Wi‑Fi), el conteo se reinicia.
- [ ] El ESP32 elige el punto de acceso con mejor señal cuando varios usan el mismo nombre de red.
- [ ] Informe final, manual de usuario y capturas del dashboard.

**Mejoras opcionales:**
- [ ] Ejecutar Mosquitto y el dashboard como servicios de systemd para que arranquen solos.
- [ ] Cambiar la contraseña del usuario `admin` y agregar gestión de usuarios.
- [ ] Usar HTTPS o un proxy inverso si el dashboard se usa fuera de la red local.
- [ ] Soportar varios dispositivos y aulas en el dashboard (el puente ya se suscribe a `utp/+/+/…`).

## Seguridad

`config.py`, `servidor/.env`, `servidor/mosquitto/passwd` y `buffer.json` contienen credenciales o datos locales y **no** se incluyen en el repositorio (ver `.gitignore`). Usa las plantillas `config.example.py` y `servidor/.env.example`.
