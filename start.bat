@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title VoiceCue

rem ---- find Python 3.12 / 3.13 / 3.14 (skip the Microsoft Store alias) ----
set "BASE="
set "CHECK=import sys; sys.exit(0 if (3,12) <= sys.version_info[:2] <= (3,14) else 1)"
for %%V in (3.13 3.12 3.14) do (
  if not defined BASE (
    py -%%V -c "%CHECK%" >nul 2>&1 && set "BASE=py -%%V"
  )
)
if not defined BASE (
  python -c "%CHECK%" >nul 2>&1 && set "BASE=python"
)
if not defined BASE (
  echo.
  echo  找不到 Python 3.12 到 3.14。這個程式沒有幫你安裝任何東西。
  echo  請到 https://www.python.org/downloads/ 下載 Python 3.13（Windows installer 64-bit），
  echo  安裝時勾選 "Add python.exe to PATH"，裝好後再雙擊 start.bat。
  echo.
  pause
  exit /b 1
)

rem ---- list packages/models and ask before installing anything ----
%BASE% install\setup_env.py %*
if errorlevel 1 (
  echo.
  pause
  exit /b 1
)

rem ---- launch (debug = keep a console window for error messages) ----
if /i "%~1"=="debug" (
  ".venv\Scripts\python.exe" -m voicecue
  pause
  exit /b
)
start "" ".venv\Scripts\pythonw.exe" -m voicecue
exit /b 0
