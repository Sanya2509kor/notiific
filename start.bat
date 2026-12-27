@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem Запускает два процесса: сайт (Django) и фоновый планировщик напоминаний.
rem Если пользуетесь виртуальным окружением, активируйте его перед запуском start.bat.

start "Notiific — сайт (http://127.0.0.1:8000)" cmd /k "python -X utf8 manage.py runserver 127.0.0.1:8000"
start "Notiific — напоминания" cmd /k "python -X utf8 manage.py run_reminders --interval 15"

echo Открыто два окна: сайт и планировщик напоминаний.
echo Не закрывайте окно планировщика — иначе уведомления не будут приходить.
timeout /t 3 >nul
start "" "http://127.0.0.1:8000/"
