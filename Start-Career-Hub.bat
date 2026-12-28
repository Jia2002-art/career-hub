@echo off
chcp 65001 >nul
title Career Hub - Local Web
cd /d "%~dp0"
python run.py web %*
if errorlevel 1 pause
