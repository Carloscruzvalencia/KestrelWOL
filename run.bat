@echo off
setlocal
cd /d "%~dp0"

:: Inicio directo sin consola ni comprobaciones bloqueantes
where pythonw >nul 2>&1
if %errorlevel% equ 0 (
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
