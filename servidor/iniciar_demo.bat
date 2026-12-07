@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 (
  echo No se encontro Python 3. Instala Python 3.10 o superior y vuelve a ejecutar este archivo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Creando entorno virtual...
  py -3 -m venv .venv
  if errorlevel 1 (
    echo No se pudo crear el entorno virtual.
    pause
    exit /b 1
  )
)

echo Comprobando dependencias...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo No se pudieron instalar las dependencias.
  pause
  exit /b 1
)

set DEMO_MODE=1
set WEB_HOST=127.0.0.1
set WEB_PORT=5000
echo.
echo Abre http://localhost:5000 cuando aparezca el mensaje del dashboard.
echo Usuario: admin    Contrasena: admin123
echo Pulsa Ctrl+C en esta ventana para detener el proyecto.
echo.
".venv\Scripts\python.exe" app.py
pause
