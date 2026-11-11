@echo off
REM ============================================
REM langGraph 项目环境激活脚本
REM 用法：双击运行，或在 PowerShell 里执行 .\activate.bat
REM ============================================
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\activate.bat" (
    echo [ERROR] 未找到 .venv，请先创建虚拟环境：
    echo     uv venv .venv --python 3.12
    echo     uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
    pause
    exit /b 1
)

call ".venv\Scripts\activate.bat"
echo.
echo ============================================
echo  langGraph 虚拟环境已激活
 echo  Python: 
 python --version
 echo  项目路径: %CD%
 echo ============================================
echo.
echo 常用命令：
 echo   python -m pytest tests -q      运行测试
 echo   uvicorn smartsvc.main:app --reload --port 8000    启动后端
 echo   python -m alembic upgrade head   执行迁移
 echo   deactivate                      退出虚拟环境
 echo.
cmd /k
