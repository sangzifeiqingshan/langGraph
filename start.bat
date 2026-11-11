@echo off
chcp 65001 >nul
title Enterprise SmartService
cd /d "%~dp0backend"

REM ============================================================
REM  Enterprise SmartService 一键启动脚本
REM  用法: start.bat          -> 本地开发模式 (API+前端:8100)
REM        start.bat docker   -> Docker Compose 全栈   (前端:18080)
REM        start.bat test     -> 运行全部测试
REM        start.bat smoke    -> 冒烟检查
REM ============================================================

if /i "%~1"=="docker" goto :docker
if /i "%~1"=="test"   goto :test
if /i "%~1"=="smoke"  goto :smoke

:local
echo [1/4] 检查虚拟环境...
if not exist .venv\Scripts\python.exe (
    echo      首次运行: 创建 .venv ...
    python -m venv .venv
)
if not exist .venv\Scripts\pip.exe (
    .venv\Scripts\python.exe -m ensurepip --upgrade >nul
)
.venv\Scripts\python.exe -m pip show fastapi >nul 2>&1
if errorlevel 1 (
    echo      安装依赖, 约 1-2 分钟...
    .venv\Scripts\python.exe -m pip install -q -e ".[dev]"
)

echo [2/4] 环境变量 (dev + SQLite, 启动时自动灌演示数据)...
set SVC_ENV=dev
set SVC_DATABASE_DSN=sqlite+aiosqlite:///./smartsvc.db
set SVC_MOCK_GATEWAY_LATENCY_MS=0
set SVC_FRONTEND_DIR=%~dp0frontend

echo [3/4] 数据库迁移 (26 张表)...
.venv\Scripts\python.exe -m alembic upgrade head
if errorlevel 1 (
    echo      迁移失败! 检查上方错误信息。
    pause
    goto :eof
)

echo [4/4] 启动服务 (单进程: API + 前端静态页)...
start "SmartService-8100" cmd /k ".venv\Scripts\python.exe -m uvicorn smartsvc.main:app --port 8100"

timeout /t 4 /nobreak >nul
echo.
echo ============================================================
echo   前端页面 : http://localhost:8100/app/
echo   后端 API : http://localhost:8100   (文档 /docs  指标 /metrics)
echo   演示账号 : 13800000001 顾客 / 13800000002 主管
echo              13800000003 财务 / 13800000004 管理员
echo              密码均为 Passw0rd!
echo   停止     : 关闭弹出的服务窗口
echo ============================================================
start "" "http://localhost:8100/app/"
echo.
echo 服务窗口已在后台运行, 本窗口可以关闭。
pause
goto :eof

:docker
echo [Docker Compose] 构建并启动 7 个服务...
docker compose up -d --build
if errorlevel 1 (
    echo compose 启动失败, 检查 Docker Desktop 是否运行。
    pause
    goto :eof
)
timeout /t 6 /nobreak >nul
echo   前端 : http://localhost:18080
echo   后端 : http://localhost:18000
echo   停止 : docker compose stop
start "" "http://localhost:18080"
pause
goto :eof

:test
if not exist .venv\Scripts\python.exe (
    echo .venv 不存在, 先运行一次 start.bat 完成初始化。
    pause
    goto :eof
)
set SVC_ENV=test
set SVC_DATABASE_DSN=sqlite+aiosqlite:///./test-run.db
.venv\Scripts\python.exe -m pytest tests -q
del /q test-run.db >nul 2>&1
pause
goto :eof

:smoke
echo 检查服务健康状态 (需先启动)...
curl -s --noproxy "*" -m 5 http://localhost:8100/healthz
echo.
curl -s --noproxy "*" -m 5 http://localhost:8100/readyz
echo.
echo 如上显示 {"status":"ok"...} 即服务正常。
goto :eof
