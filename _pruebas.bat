@echo off
chcp 65001 >nul
cd /d "%~dp0"
set LOG=%~dp0_pruebas_log.txt
set PY=python
if exist "venv\Scripts\python.exe" set PY=venv\Scripts\python.exe
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
if exist "env\Scripts\python.exe" set PY=env\Scripts\python.exe

echo ==== PYTHON ==== > "%LOG%"
%PY% --version >> "%LOG%" 2>&1
echo. >> "%LOG%"
echo ==== CHECK ==== >> "%LOG%"
%PY% manage.py check >> "%LOG%" 2>&1
echo. >> "%LOG%"
echo ==== TESTS ==== >> "%LOG%"
%PY% manage.py test reservas -v 2 >> "%LOG%" 2>&1
echo. >> "%LOG%"
echo ==== LIMPIAR_DATOS DRY-RUN (BD local) ==== >> "%LOG%"
%PY% manage.py limpiar_datos --dry-run >> "%LOG%" 2>&1
echo. >> "%LOG%"
echo ==== GIT ==== >> "%LOG%"
git branch --show-current >> "%LOG%" 2>&1
git status --short >> "%LOG%" 2>&1
git remote -v >> "%LOG%" 2>&1
echo. >> "%LOG%"
echo ==== FIN ==== >> "%LOG%"
