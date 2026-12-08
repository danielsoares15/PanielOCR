@echo off
chcp 65001 >nul
title Gestão de Clientes - Desktop
cd /d "%~dp0"

set "PYTHON_CMD=python"
set "PYTHONW_CMD=pythonw"
if exist ".venv\Scripts\python.exe" (
    set "PYTHON_CMD=.venv\Scripts\python.exe"
    if exist ".venv\Scripts\pythonw.exe" (
        set "PYTHONW_CMD=.venv\Scripts\pythonw.exe"
    ) else (
        set "PYTHONW_CMD=.venv\Scripts\python.exe"
    )
)

"%PYTHON_CMD%" --version >nul 2>&1
if errorlevel 1 (
    echo [ERRO] Python nao encontrado no PATH.
    echo Instale o Python 3.11 ou superior e tente novamente.
    pause
    exit /b 1
)

"%PYTHON_CMD%" -c "import customtkinter" >nul 2>&1
if errorlevel 1 (
    echo Instalando interface desktop customtkinter...
    "%PYTHON_CMD%" -m pip install customtkinter
    if errorlevel 1 (
        echo [ERRO] Falha ao instalar customtkinter.
        pause
        exit /b 1
    )
)

start "" "%PYTHONW_CMD%" "%~dp0desktop_app.py"
exit /b 0
