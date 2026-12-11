@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 自动对口型 · 粘土版
echo 正在启动本地服务（浏览器壳）...
".venv\Scripts\python.exe" -m desktop.server
if errorlevel 1 (
  echo.
  echo 启动失败，请截图上面的报错发给开发者。
  pause
)
