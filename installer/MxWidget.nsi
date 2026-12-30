; GxGet — instalador (NSIS 3, Unicode)
; (C) 2026 Gx. Todos os direitos reservados.

Unicode true

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"

!define APP_NAME "GxGet"
!define APP_VERSION "1.3.3"
!define APP_PUBLISHER "Gx"
!define APP_COPYRIGHT "© 2026 Gx. Todos os direitos reservados."
!define APP_TAGLINE "GxGet - suas fotos, música, Pinterest, TikTok e videoclipe na tela"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\GxGet"
!define APP_KEY "Software\Gx\GxGet"

!ifndef PROJ
  !define PROJ "C:\Users\Mx\Desktop\Provas_BB_Agente_Tecnologia\MxWidget"
!endif
!ifndef OUTDIR
  !define OUTDIR "${PROJ}\dist"
!endif
!define PAYLOAD "${PROJ}\installer\build\payload\GxGet"

Name "${APP_NAME} ${APP_VERSION}"
OutFile "${OUTDIR}\GxGet-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\${APP_NAME}"
InstallDirRegKey HKCU "${APP_KEY}" "InstallDir"
RequestExecutionLevel user
ShowInstDetails show
ShowUninstDetails show
SetCompressor /SOLID lzma
BrandingText "${APP_NAME} ${APP_VERSION}  -  ${APP_PUBLISHER}"

VIProductVersion "1.3.3.0"
VIAddVersionKey /LANG=1046 "ProductName" "${APP_NAME}"
VIAddVersionKey /LANG=1046 "ProductVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=1046 "FileVersion" "1.3.3.0"
VIAddVersionKey /LANG=1046 "FileDescription" "Instalador do ${APP_NAME}"
VIAddVersionKey /LANG=1046 "CompanyName" "${APP_PUBLISHER}"
VIAddVersionKey /LANG=1046 "LegalCopyright" "© 2026 Gx. Todos os direitos reservados."
VIAddVersionKey /LANG=1046 "OriginalFilename" "GxGet-Setup.exe"

; ---------------- interface (MUI2) ----------------
!define MUI_ICON "${PROJ}\assets\icone-app.ico"
!define MUI_UNICON "${PROJ}\assets\icone-app.ico"
!define MUI_ABORTWARNING

!define MUI_WELCOMEPAGE_TITLE "Bem-vindo à instalação do ${APP_NAME}"
!define MUI_WELCOMEPAGE_TEXT "Este assistente vai instalar o ${APP_NAME} ${APP_VERSION} no seu computador.$\r$\n$\r$\nO ${APP_NAME} é um widget flutuante com as suas fotos e GIFs em slideshow, Pinterest, TikTok, busca e reprodução de música (Spotify, YouTube e SoundCloud), videoclipe com ajuste livre e controles do Spotify.$\r$\n$\r$\n© 2026 Gx. Todos os direitos reservados.$\r$\n$\r$\nClique em Avançar para continuar."

!define MUI_LICENSEPAGE_TEXT_TOP "Leia os termos de uso e os direitos autorais do ${APP_NAME}."
!define MUI_LICENSEPAGE_TEXT_BOTTOM "Para instalar o ${APP_NAME}, aceite os termos acima."

!define MUI_COMPONENTSPAGE_SMALLDESC
!define MUI_DIRECTORYPAGE_TEXT_TOP "Escolha a pasta onde o ${APP_NAME} será instalado. As suas fotos e configurações ficam em outra pasta (%APPDATA%\${APP_NAME}) e não são apagadas em atualizações."

!define MUI_FINISHPAGE_TITLE "Instalação do ${APP_NAME} concluída"
!define MUI_FINISHPAGE_TEXT "${APP_NAME} ${APP_VERSION} foi instalado no seu computador.$\r$\n$\r$\n${APP_COPYRIGHT}$\r$\n$\r$\nAtalhos criados: Área de Trabalho e Menu Iniciar."
!define MUI_FINISHPAGE_RUN "$INSTDIR\runtime\pythonw.exe"
!define MUI_FINISHPAGE_RUN_FUNCTION RunGxGet
!define MUI_FINISHPAGE_RUN_TEXT "Abrir o ${APP_NAME} agora"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${PROJ}\LICENSE.txt"
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "PortugueseBR"

; ---------------- textos das seções ----------------
LangString DESC_SecApp ${LANG_PORTUGUESEBR} "O ${APP_NAME}: widget de fotos e GIFs com Pinterest, TikTok, música (Spotify, YouTube e SoundCloud) e videoclipe. Inclui o runtime próprio (Python + PySide6) — não precisa instalar mais nada."
LangString DESC_SecDesktop ${LANG_PORTUGUESEBR} "Cria um atalho do ${APP_NAME} na Área de Trabalho."
LangString DESC_SecStartup ${LANG_PORTUGUESEBR} "Abre o ${APP_NAME} sozinho ao entrar no Windows."

; ---------------- funções ----------------
!macro StopGxGet
  ; fecha o GxGet em execucao; o script fica num arquivo a parte para nao
  ; depender de aspas/expansao do cmd
  FileOpen $9 "$TEMP\gxget_stop.ps1" w
  FileWrite $9 "param([string]$$Dir)$\r$\n"
  FileWrite $9 "$$Dir = $$Dir.TrimEnd('\')$\r$\n"
  FileWrite $9 "$$ids = @()$\r$\n"
  FileWrite $9 "try {$\r$\n"
  FileWrite $9 "  $$ids = Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object { $$_.Name -like 'python*' -and ($$_.ExecutablePath -like ($$Dir + '\*') -or $$_.CommandLine -like ('*' + $$Dir + '*widget.py*')) } | ForEach-Object { $$_.ProcessId }$\r$\n"
  FileWrite $9 "} catch {}$\r$\n"
  FileWrite $9 "if (-not $$ids) {$\r$\n"
  FileWrite $9 "  $$ids = Get-Process -Name python,pythonw -ErrorAction SilentlyContinue | Where-Object { $$_.Path -like ($$Dir + '\*') } | ForEach-Object { $$_.Id }$\r$\n"
  FileWrite $9 "}$\r$\n"
  FileWrite $9 "foreach ($$procId in @($$ids)) { Stop-Process -Id $$procId -Force -ErrorAction SilentlyContinue }$\r$\n"
  FileClose $9
  nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$TEMP\gxget_stop.ps1" "$INSTDIR"'
  Pop $0
  Delete "$TEMP\gxget_stop.ps1"
!macroend

Function RunGxGet
  SetOutPath "$INSTDIR"
  Exec '"$INSTDIR\runtime\pythonw.exe" "$INSTDIR\widget.py"'
FunctionEnd

; ---------------- seções ----------------
Section "GxGet (obrigatório)" SecApp
  SectionIn RO
  SetShellVarContext current
  SetOutPath "$INSTDIR"

  ; fecha o GxGet se já estiver aberto (para poder atualizar os arquivos)
  !insertmacro StopGxGet
  Sleep 500

  ; limpa binários de uma instalação anterior (dados do usuário ficam em %APPDATA%\GxGet)
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\assets"

  File /r /x __pycache__ /x *.pyc "${PAYLOAD}\*.*"

  WriteUninstaller "$INSTDIR\Uninstall.exe"

  ; Registro em Aplicativos instalados
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\assets\icone-app.ico"
  WriteRegStr HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegStr HKCU "${UNINST_KEY}" "Comments" "${APP_COPYRIGHT}"
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD HKCU "${UNINST_KEY}" "EstimatedSize" "$0"

  WriteRegStr HKCU "${APP_KEY}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${APP_KEY}" "Version" "${APP_VERSION}"

  ; Menu Iniciar
  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\runtime\pythonw.exe" '"$INSTDIR\widget.py"' "$INSTDIR\assets\icone-app.ico" 0 SW_SHOWNORMAL "" "${APP_TAGLINE}"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\Desinstalar ${APP_NAME}.lnk" "$INSTDIR\Uninstall.exe" "" "$INSTDIR\Uninstall.exe" 0
SectionEnd

Section "Atalho na Área de Trabalho" SecDesktop
  SetShellVarContext current
  CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\runtime\pythonw.exe" '"$INSTDIR\widget.py"' "$INSTDIR\assets\icone-app.ico" 0 SW_SHOWNORMAL "" "${APP_TAGLINE}"
SectionEnd

Section "Iniciar com o Windows" SecStartup
  SetShellVarContext current
  CreateShortCut "$SMSTARTUP\${APP_NAME}.lnk" "$INSTDIR\runtime\pythonw.exe" '"$INSTDIR\widget.py"' "$INSTDIR\assets\icone-app.ico" 0 SW_SHOWNORMAL "" "${APP_TAGLINE}"
SectionEnd

Section "Uninstall"
  SetShellVarContext current

  ; fecha o GxGet se estiver aberto
  !insertmacro StopGxGet
  Sleep 600

  ; desfaz o boost do Equalizer APO, se existir (sem exigir administrador)
  nsExec::ExecToLog 'powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $$p = (Get-ItemProperty -LiteralPath $\"HKLM:\SOFTWARE\EqualizerAPO$\" -ErrorAction Stop).ConfigPath; if ($$p) { Set-Content -LiteralPath (Join-Path $$p $\"spotify_widget_boost.txt$\") -Value @($\"Device: all$\", $\"Preamp: 0.0 dB$\") -Encoding ASCII -ErrorAction SilentlyContinue } } catch {}"'
  Pop $0

  Delete "$DESKTOP\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\Desinstalar ${APP_NAME}.lnk"
  RMDir "$SMPROGRAMS\${APP_NAME}"
  Delete "$SMSTARTUP\${APP_NAME}.lnk"

  DeleteRegKey HKCU "${UNINST_KEY}"
  DeleteRegKey HKCU "${APP_KEY}"

  ; pergunta se remove também fotos e configurações (%APPDATA%\GxGet)
  IfSilent keep_data
  MessageBox MB_YESNO|MB_ICONQUESTION "Deseja remover também as suas fotos e configurações do ${APP_NAME}?$\r$\n$\r$\nSim: apaga a pasta $APPDATA\${APP_NAME} (inclui as fotos que você adicionou ao app e os caches).$\r$\nNão: mantém tudo guardado para uma próxima instalação." IDNO keep_data
  RMDir /r "$APPDATA\${APP_NAME}"
keep_data:

  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\assets"
  Delete "$INSTDIR\widget.py"
  Delete "$INSTDIR\pinterest.py"
  Delete "$INSTDIR\tiktok.py"
  Delete "$INSTDIR\video_clip.py"
  Delete "$INSTDIR\music_player.py"
  Delete "$INSTDIR\storage.py"
  Delete "$INSTDIR\boost.py"
  Delete "$INSTDIR\spotify_backend.py"
  Delete "$INSTDIR\requirements.txt"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\LICENSE.txt"
  Delete "$INSTDIR\INSTALAR-BOOST.bat"
  Delete "$INSTDIR\EqualizerAPO-x64-1.4.2.exe"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd

; ---------------- descrições das seções ----------------
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecApp} $(DESC_SecApp)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} $(DESC_SecDesktop)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecStartup} $(DESC_SecStartup)
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Function .onInit
  ; "Iniciar com o Windows" vem desmarcado (pode ser ativado depois no próprio app)
  SectionSetFlags ${SecStartup} 0
FunctionEnd
