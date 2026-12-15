@echo off
setlocal
cd /d "%~dp0"

:: Si existe entorno virtual local con dependencias, iniciar directamente sin consola
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0packaging\gui.pyw"
    exit /b 0
)

:: Comprobar Python global e instalar dependencias faltantes antes de lanzar sin consola
where pythonw >nul 2>&1
if %errorlevel% equ 0 (
    python -B -c "import customtkinter, PIL, pystray" >nul 2>&1
    if %errorlevel% neq 0 (
        title KestrelWOL - Instalando dependencias
        echo [*] Instalando dependencias requeridas de Python...
        python -m pip install -r "%~dp0requirements.txt"
        if %errorlevel% neq 0 (
            echo [x] Error instalando dependencias desde requirements.txt
            pause
            exit /b 1
        )
    )
    start "" pythonw "%~dp0packaging\gui.pyw"
    exit /b 0
)

:: Solo si Python no esta instalado se muestra la instalacion automatica
title KestrelWOL - Instalacion inicial
echo [!] Python no encontrado. Instalando Python 3.12 via Winget...
winget install -e --id Python.Python.3.12 --scope machine
if %errorlevel% neq 0 (
    echo [x] No se pudo instalar Python automaticamente.
    echo     Instala Python 3.10+ manualmente desde https://python.org
    pause
    exit /b 1
)
echo [+] Python instalado correctamente. Vuelve a abrir KestrelWOL.
pause
exit /b 0
