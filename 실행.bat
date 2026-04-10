@echo off
cd /d "%~dp0"

python dashboard\generate_report.py
pause
