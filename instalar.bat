@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    py -3.12 -m venv .venv 2>nul || python -m venv .venv
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
echo.
echo Ambiente de desenvolvimento pronto. Para instalar o app de verdade, use dist\GxGet-Setup.exe.
pause