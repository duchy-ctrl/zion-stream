@echo off
title Zion Stream - instalare
set DIR=C:\ZionStream
mkdir "%DIR%" 2>nul

echo [1/6] Opresc versiunile vechi si toti paznicii...
rem opreste toti paznicii (cmd-urile care ruleaza zion-watchdog.bat)
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*zion-watchdog*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
rem opreste aplicatia de mai multe ori, ca sa prindem eventuale relansari
for /L %%i in (1,1,5) do (
  taskkill /f /im ZionStream.exe >nul 2>&1
  timeout /t 1 /nobreak >nul
)

echo [2/6] Descarc ultima versiune (intr-un fisier nou, ca sa nu fie blocat)...
del /f /q "%DIR%\ZionStream-new.exe" >nul 2>&1
curl -L -o "%DIR%\ZionStream-new.exe" https://github.com/duchy-ctrl/zion-stream/releases/latest/download/ZionStream.exe
if not exist "%DIR%\ZionStream-new.exe" (
  echo.
  echo EROARE la descarcare. Verifica internetul si incearca din nou.
  pause
  exit /b 1
)

echo [3/6] Instalez versiunea descarcata...
del /f /q "%DIR%\ZionStream.exe" >nul 2>&1
move /y "%DIR%\ZionStream-new.exe" "%DIR%\ZionStream.exe" >nul 2>&1

echo [4/6] Pun paznicul si pornirea automata cu Windows...
> "%DIR%\zion-watchdog.bat" (
  echo @echo off
  echo cd /d "%%~dp0"
  echo :loop
  echo if exist "ZionStream-new.exe" move /y "ZionStream-new.exe" "ZionStream.exe" ^>nul 2^>^&1
  echo if exist "ZionStream.exe" ^(ZionStream.exe^) else ^(timeout /t 10 /nobreak ^>nul^)
  echo timeout /t 4 /nobreak ^>nul
  echo goto loop
)
> "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ZionStream.vbs" (
  echo Set ws = CreateObject("WScript.Shell"^)
  echo ws.Run """%DIR%\zion-watchdog.bat""", 0, False
)

echo [5/6] Firewall si scurtatura pe Desktop...
netsh advfirewall firewall delete rule name="Zion Stream" >nul 2>&1
rem profile=any: Windows marcheaza des reteaua localului ca "Public" si altfel telefoanele sunt blocate
netsh advfirewall firewall add rule name="Zion Stream" dir=in action=allow protocol=TCP localport=8321 profile=any >nul 2>&1
(
  echo [InternetShortcut]
  echo URL=http://localhost:8321
  echo IconIndex=23
  echo IconFile=%%SystemRoot%%\System32\SHELL32.dll
) > "%USERPROFILE%\Desktop\Zion Stream.url"

echo [6/6] Pornesc aplicatia (prin paznic)...
wscript "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ZionStream.vbs"
timeout /t 6 /nobreak >nul
start http://localhost:8321

echo.
echo GATA! Dublu-click pe "Zion Stream" de pe Desktop.
echo De acum: pornire automata, auto-reparare si buton "Verifica update" in aplicatie.
echo (Poti inchide orice alta fereastra de instalare ramasa deschisa.)
pause
