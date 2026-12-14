@echo off
chcp 65001 >nul
rem 用本机 Python 运行每日推送；脚本与日志均相对本目录，计划任务里直接指向本 bat 即可
cd /d "%~dp0"
python -X utf8 naiyuanwai_push.py >> task_run.log 2>&1
