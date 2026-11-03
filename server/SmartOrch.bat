@echo off
rem Arranca el servidor SmartOrch desde la carpeta del script (server/)
cd /d "%~dp0"
python run.py
pause
