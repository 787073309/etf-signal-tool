@echo off
chcp 65001 >nul
rem 双击本文件即可启动「境外 ETF 牛熊信号工具」
rem 若提示缺少依赖，请先执行： python -m pip install -r requirements.txt
cd /d "%~dp0"
python -X utf8 run_tool.py
if errorlevel 1 (
    echo.
    echo 启动失败，请把上面的错误信息发给开发者。
    pause
)