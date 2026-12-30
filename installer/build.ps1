# GxGet - gera dist\GxGet-Setup.exe (NSIS)
# (C) 2026 Gx. Todos os direitos reservados.
#
# Uso:
#   powershell -ExecutionPolicy Bypass -File installer\build.ps1
#   powershell -ExecutionPolicy Bypass -File installer\build.ps1 -SkipRuntime   # reaproveita Python/wheels ja baixados
#   powershell -ExecutionPolicy Bypass -File installer\build.ps1 -NoCompile     # so monta o payload

param(
    [switch]$SkipRuntime,
    [switch]$NoCompile
)

$ErrorActionPreference = "Stop"
$Proj = Split-Path -Parent $PSScriptRoot
$Build = Join-Path $PSScriptRoot "build"
$Payload = Join-Path $Build "payload\GxGet"
$Runtime = Join-Path $Payload "runtime"
$Site = Join-Path $Runtime "Lib\site-packages"
$Wheels = Join-Path $Build "wheels"
$PyEmbedZip = Join-Path $Build "python-3.12.10-embed-amd64.zip"
$PyEmbedUrl = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
$Pkgs = @("PySide6-Essentials==6.12.1", "PySide6-Addons==6.12.1", "shiboken6==6.12.1", "pycaw==20260927", "comtypes==1.5.1", "psutil==7.2.2", "yt-dlp==2026.12.12")
$Makensis = "C:\Program Files (x86)\NSIS\makensis.exe"
# Do PySide6-Addons so entra o necessario para tocar video (QtMultimedia + FFmpeg);
# do yt-dlp entra a pasta yt_dlp inteira.
$AddonFiles = @(
    "PySide6/QtMultimedia.pyd", "PySide6/Qt6Multimedia.dll", "PySide6/avcodec-63.dll",
    "PySide6/avformat-63.dll", "PySide6/avutil-61.dll", "PySide6/swresample-7.dll",
    "PySide6/swscale-10.dll", "PySide6/QtMultimedia.pyi",
    "PySide6/plugins/multimedia/ffmpegmediaplugin.dll",
    "PySide6/plugins/multimedia/windowsmediaplugin.dll"
)

New-Item -ItemType Directory -Force -Path $Build, $Payload, (Join-Path $Payload "assets"), $Wheels | Out-Null

if (-not $SkipRuntime) {
    Write-Host "== Baixando Python embarcadivel 3.12.10 =="
    Invoke-WebRequest -Uri $PyEmbedUrl -OutFile $PyEmbedZip -UseBasicParsing -TimeoutSec 120
    if (Test-Path $Runtime) { Remove-Item $Runtime -Recurse -Force }
    Expand-Archive -LiteralPath $PyEmbedZip -DestinationPath $Runtime -Force

    Write-Host "== Baixando wheels =="
    $PySys = (Get-Command py -ErrorAction SilentlyContinue)
    if ($PySys) { $py = "py"; $pyArgs = @("-3.12", "-m", "pip") }
    else { $py = "python"; $pyArgs = @("-m", "pip") }
    & $py @pyArgs download --disable-pip-version-check --only-binary=:all: --no-deps -d $Wheels @Pkgs
    if ($LASTEXITCODE -ne 0) { throw "pip download falhou" }

    Write-Host "== Extraindo wheels para o runtime =="
    New-Item -ItemType Directory -Force -Path $Site | Out-Null
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    Get-ChildItem $Wheels -Filter *.whl | ForEach-Object {
        if ($_.Name -like "pyside6_addons-*") {
            $zip = [System.IO.Compression.ZipFile]::OpenRead($_.FullName)
            foreach ($entry in $zip.Entries) {
                if ($AddonFiles -contains $entry.FullName) {
                    $dest = Join-Path $Site ($entry.FullName -replace "/", "\")
                    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
                    [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $dest, $true)
                }
            }
            $zip.Dispose()
            Write-Host ("  " + $_.Name + " (subconjunto de midia)")
        } elseif ($_.Name -like "yt_dlp-*") {
            $zip = [System.IO.Compression.ZipFile]::OpenRead($_.FullName)
            $count = 0
            foreach ($entry in $zip.Entries) {
                if ($entry.FullName -like "yt_dlp/*" -and -not $entry.FullName.EndsWith("/")) {
                    $dest = Join-Path $Site ($entry.FullName -replace "/", "\")
                    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
                    [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $dest, $true)
                    $count++
                }
            }
            $zip.Dispose()
            Write-Host ("  " + $_.Name + " ($count arquivos)")
        } else {
            [System.IO.Compression.ZipFile]::ExtractToDirectory($_.FullName, $Site)
            Write-Host ("  " + $_.Name)
        }
    }

    $pth = Join-Path $Runtime "python312._pth"
    Set-Content -LiteralPath $pth -Value ("python312.zip`r`n.`r`nLib\site-packages`r`n..`r`n# Uncomment to run site.main() automatically`r`n#import site`r`n") -Encoding ASCII -NoNewline
}

Write-Host "== Copiando arquivos do GxGet =="
$files = @("widget.py", "pinterest.py", "tiktok.py", "video_clip.py", "music_player.py", "storage.py", "boost.py", "spotify_backend.py", "updater.py", "requirements.txt", "README.md", "LICENSE.txt", "INSTALAR-BOOST.bat", "EqualizerAPO-x64-1.4.2.exe")
foreach ($f in $files) { Copy-Item -LiteralPath (Join-Path $Proj $f) -Destination (Join-Path $Payload $f) -Force }
Copy-Item -LiteralPath (Join-Path $Proj "assets\icone-app.ico") -Destination (Join-Path $Payload "assets\icone-app.ico") -Force
Copy-Item -LiteralPath (Join-Path $Proj "assets\icone-app.png") -Destination (Join-Path $Payload "assets\icone-app.png") -Force
Get-ChildItem $Payload -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force

Write-Host ("== Payload: {0:N1} MB ==" -f ((Get-ChildItem $Payload -Recurse -File | Measure-Object Length -Sum).Sum / 1MB))
if ($NoCompile) { return }

if (-not (Test-Path -LiteralPath $Makensis)) { throw "NSIS nao encontrado em $Makensis" }
New-Item -ItemType Directory -Force -Path (Join-Path $Proj "dist") | Out-Null
Write-Host "== Compilando instalador =="
& $Makensis /V2 "/DPROJ=$Proj" (Join-Path $PSScriptRoot "MxWidget.nsi")
if ($LASTEXITCODE -ne 0) { throw "makensis falhou (exit $LASTEXITCODE)" }
$exe = Join-Path $Proj "dist\GxGet-Setup.exe"
Write-Host ("== Pronto: {0} ({1:N1} MB) ==" -f $exe, ((Get-Item $exe).Length / 1MB))
