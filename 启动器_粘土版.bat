@echo off
cd /d "%~dp0"
title LipSync Clay
".venv\Scripts\python.exe" -m desktop.server
if errorlevel 1 pause
