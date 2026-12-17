@echo off
rem Lance l'interface graphique de Veille Telegram
cd /d "%~dp0"
python -m veille_tg
if errorlevel 1 pause
