@echo off
setlocal
set "PROJECT_ROOT=%~dp0"
set "TEMP=%~dp0data\tmp"
set "TMP=%TEMP%"
if not exist "%TEMP%" mkdir "%TEMP%"
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $root=(Get-Item -LiteralPath $env:PROJECT_ROOT).FullName; $target=Join-Path $root 'WaveDesk.lnk'; $shell=New-Object -ComObject WScript.Shell; $link=$shell.CreateShortcut($target); $link.TargetPath=Join-Path $root 'WaveDesk.vbs'; $link.WorkingDirectory=$root; $link.IconLocation=(Join-Path $root 'frontend\wavedesk.ico')+',0'; $link.Description='WaveDesk'; $link.Save(); Write-Output $target"
exit /b %errorlevel%
