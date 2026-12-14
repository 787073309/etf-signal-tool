@echo off
chcp 65001 >nul
rem ETF择时每日提醒
rem 用法：
rem   run_timing.bat                 按当前时间自动选时点
rem   run_timing.bat --slot pre_open 指定盘前
rem   run_timing.bat --slot post_close 指定收盘后
rem   run_timing.bat --all           依次跑两个时点
rem   run_timing.bat --dry-run       只看结果不推送
cd /d "%~dp0.."
set PY="C:\Program Files\Python314\python.exe"
set SCRIPT="%~dp0timing_alert.py"
set LOG="%~dp0timing.log"

echo %* | findstr /C:"--all" >nul
if errorlevel 1 goto single

%PY% -X utf8 %SCRIPT% --slot pre_open  %* >> %LOG% 2>&1
%PY% -X utf8 %SCRIPT% --slot post_close %* >> %LOG% 2>&1
exit /b 0

:single
%PY% -X utf8 %SCRIPT% %* >> %LOG% 2>&1