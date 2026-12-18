@echo off
setlocal DisableDelayedExpansion
title Synap Angelita - HTTP local y HTTPS externo

set "PUBLIC_URL=https://synap.angelitagolosinas.com.ar"

echo =============================================================
echo Synap Angelita: HTTP local + HTTPS externo
echo =============================================================
echo Dominio publico: %PUBLIC_URL%
echo Acceso local: http://127.0.0.1:8000/login/
echo No se mostraran claves. El archivo .env tendra una copia de seguridad.
echo.

where wsl.exe >nul 2>&1
if errorlevel 1 (
    echo ERROR: Ejecutar este BAT en Windows de Angelita con WSL instalado.
    goto :error
)

netstat -ano -p tcp | findstr /R /C:"0.0.0.0:8000" >nul
if not errorlevel 1 (
    echo ERROR: Windows tiene el puerto 8000 abierto en todas las interfaces.
    echo No se cambiara .env hasta revisar quien usa ese puerto.
    netstat -ano -p tcp | findstr ":8000"
    goto :error
)

echo [1/6] Verificando proyecto y Docker en WSL...
wsl.exe -e bash -lc "cd ~/Synap && test -f docker-compose.yml && test -f .env && docker compose version >/dev/null"
if errorlevel 1 goto :error

echo [2/6] Descargando la correccion sin borrar cambios locales...
wsl.exe -e bash -lc "cd ~/Synap && git switch codex/stock-transfer-recepcion && git pull --ff-only origin codex/stock-transfer-recepcion"
if errorlevel 1 (
    echo ERROR: Git no pudo actualizar. No se borro ni se modifico el trabajo local.
    goto :error
)

echo [3/6] Respaldando y configurando .env para ambos accesos...
wsl.exe -e bash -lc "cd ~/Synap && python3 scripts/configurar_angelita_doble_acceso.py --public-url %PUBLIC_URL% && docker compose config --quiet"
if errorlevel 1 (
    echo ERROR: Revisar la copia .env.before-dual-access-* en ~/Synap.
    goto :error
)

echo [4/6] Recreando la aplicacion y verificando Django...
wsl.exe -e bash -lc "cd ~/Synap && docker compose up -d --build app && docker compose exec -T app python manage.py check && docker compose exec -T app python manage.py test django_project.tests.test_loopback_http"
if errorlevel 1 (
    echo ERROR: Aplicacion o comprobaciones Django fallaron.
    echo Ver los ultimos errores: wsl -e bash -lc ""cd ~/Synap ^&^& docker compose logs --tail=80 app""
    goto :error
)

echo [5/6] Probando HTTP local en WSL y Windows...
wsl.exe -e bash -lc "for i in {1..36}; do curl -sSI --max-time 5 http://127.0.0.1:8000/login/ | grep -q ' 200 ' && exit 0; sleep 5; done; exit 1"
if errorlevel 1 (
    echo ERROR: El login no responde 200 por HTTP dentro de WSL.
    goto :error
)
set "LOCAL_CODE="
for /f "delims=" %%H in ('curl.exe --noproxy "*" -s -o NUL -w "%%{http_code}" --max-time 10 http://127.0.0.1:8000/login/') do set "LOCAL_CODE=%%H"
if not "%LOCAL_CODE%"=="200" (
    echo ERROR: Windows no recibio HTTP 200 en localhost. Codigo: %LOCAL_CODE%
    echo Compartir tambien la salida de Diagnosticar_Synap_Angelita_Windows.bat.
    goto :error
)

echo [6/6] Probando HTTPS externo desde este servidor...
set "EXTERNAL_CODE="
for /f "delims=" %%H in ('curl.exe --noproxy "*" -L -s -o NUL -w "%%{http_code}" --max-time 20 "%PUBLIC_URL%/login/"') do set "EXTERNAL_CODE=%%H"
if "%EXTERNAL_CODE%"=="200" (
    set "EXTERNAL_OK=1"
    echo HTTPS externo responde 200 desde este servidor.
) else (
    echo AVISO: HTTPS externo no se pudo verificar desde este servidor ^(codigo %EXTERNAL_CODE%^).
    echo Comprobar desde un telefono con datos moviles. El proxy y certificado HTTPS no se modificaron.
)

echo.
echo Acceso local verificado: http://127.0.0.1:8000/login/
echo Externo: %PUBLIC_URL%/login/
echo El puerto 8000 sigue limitado a 127.0.0.1.
wsl.exe -e bash -lc "cd ~/Synap && git rev-parse --short HEAD && docker compose ps"
if not defined EXTERNAL_OK echo El HTTPS externo requiere comprobacion desde otra red.
goto :fin

:error
echo.
echo La configuracion no quedo verificada. Compartir esta salida completa.

:fin
echo.
pause
endlocal
