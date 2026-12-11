@echo off
chcp 65001 >nul
title Publieur Instagram ^& Facebook
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Premiere installation : creation de l'environnement Python...
  where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
  if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Python est introuvable. Installez Python 3.10 ou plus recent depuis https://www.python.org/downloads/
    echo en cochant "Add python.exe to PATH", puis relancez ce fichier.
    pause
    exit /b 1
  )
)

where git >nul 2>nul && (
  echo Recuperation des derniers reglages et mises a jour...
  git pull --ff-only --quiet --autostash
)

echo Verification des dependances...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 (
  echo Echec de l'installation des dependances.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" run.py
pause
