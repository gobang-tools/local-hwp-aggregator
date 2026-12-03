@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set HWP_AGG_PORT=8040
echo 한글 양식 통일·부서 취합기 시작: http://127.0.0.1:%HWP_AGG_PORT%
start "" "http://127.0.0.1:%HWP_AGG_PORT%"
python -m hwp_aggregator.server
if errorlevel 1 (
  py -3 -m hwp_aggregator.server
)
pause
