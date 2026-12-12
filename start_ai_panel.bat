@echo off
chcp 936 >nul
cd /d %~dp0
set AI_ELECTRODE_HOME=%~dp0
python engine\gui.py
if errorlevel 1 pause
