@echo off
setlocal EnableExtensions
title GxGet - Volume acima de 100%%
set "APP=%~dp0"
set "EXE=%~dp0EqualizerAPO-x64-1.4.2.exe"
set "SHA=7403be7427bbe1936a40dded082829b6e217fc4f5990fee5cba501f0ae055afa"

reg query "HKLM\SOFTWARE\EqualizerAPO" /v ConfigPath >nul 2>nul && goto reiniciar

rem ---- precisa de administrador para instalar ----
net session >nul 2>nul
if errorlevel 1 (
  echo Pedindo permissao de administrador...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" >nul 2>nul
  if errorlevel 1 (
    echo Nao consegui pedir a permissao. Clique com o botao direito neste arquivo e escolha "Executar como administrador".
    pause
  )
  exit /b
)

if not exist "%EXE%" (
  echo O instalador EqualizerAPO-x64-1.4.2.exe nao foi encontrado ao lado deste arquivo.
  pause & exit /b 1
)
set "HASH="
for /f "usebackq tokens=*" %%H in (`powershell -NoProfile -Command "(Get-FileHash -Algorithm SHA256 -LiteralPath '%EXE%').Hash"`) do set "HASH=%%H"
if /i not "%HASH%"=="%SHA%" (
  echo O instalador nao confere com o original ^(hash diferente^). Instalacao cancelada.
  pause & exit /b 1
)

echo.
echo Vou abrir o instalador do Equalizer APO ^(gratuito e de codigo aberto^).
echo Na tela que abrir:
echo   1. Clique em Next / I Agree / Install.
echo   2. No final abre o "Device Selector": marque a SAIDA DE SOM que voce usa
echo      ^(ex.: Fones de ouvido - JBL Tune Buds 2, alto-falantes do monitor^) e clique em OK.
echo   3. Termine o instalador ^(Finish^). O som do PC reinicia por 1 segundo.
echo.
echo Abrindo o instalador em 6 segundos...
timeout /t 6 /nobreak >nul

"%EXE%"
if errorlevel 1 (
  echo.
  echo O instalador terminou com erro. Nada foi alterado no GxGet.
  pause & exit /b 1
)

reg query "HKLM\SOFTWARE\EqualizerAPO" /v ConfigPath >nul 2>nul
if errorlevel 1 (
  echo.
  echo O Equalizer APO nao foi instalado. Tente de novo.
  pause & exit /b 1
)

:reiniciar
echo.
echo Reabrindo o GxGet...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*GxGet*widget.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>nul
ping -n 2 127.0.0.1 >nul
set "LNK=%USERPROFILE%\Desktop\GxGet.lnk"
if exist "%LNK%" (
  start "" "%LNK%"
) else if exist "%APP%runtime\pythonw.exe" (
  start "" /d "%APP%" "%APP%runtime\pythonw.exe" "%APP%widget.py"
) else if exist "%APP%.venv\Scripts\pythonw.exe" (
  start "" /d "%APP%" "%APP%.venv\Scripts\pythonw.exe" "%APP%widget.py"
) else if exist "%APP%widget.py" (
  start "" /d "%APP%" py -3.12w "%APP%widget.py"
)
ping -n 3 127.0.0.1 >nul
echo.
echo Pronto! Abra o volume no GxGet e arraste alem de 100%%: a barra fica laranja e vai ate 200%%.
echo O ganho vale para o som do PC nas saidas marcadas no Device Selector; ao sair do GxGet ele volta a 100%%.
echo.
powershell -NoProfile -Command "if (Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*GxGet*widget.py*' }) { exit 0 } else { exit 1 }" >nul 2>nul
if not errorlevel 1 (
  echo GxGet aberto.
) else (
  echo Atencao: o GxGet nao parece ter aberto. Use o atalho "GxGet" na Area de Trabalho.
)
echo.
echo Esta janela fecha sozinha em 10 segundos...
timeout /t 10 /nobreak >nul
exit /b 0
