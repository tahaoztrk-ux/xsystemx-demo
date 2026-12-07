@echo off
setlocal
cd /d "%~dp0"
if not exist ".env" (
  echo .env dosyasi bulunamadi. README.md kurulum adimlarini uygulayin.
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Sanal ortam bulunamadi. README.md kurulum adimlarini uygulayin.
  exit /b 1
)
".venv\Scripts\python.exe" kurulum.py baglanti
if errorlevel 1 exit /b 1
start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:5001/giris"
".venv\Scripts\python.exe" app.py
exit /b %errorlevel%
