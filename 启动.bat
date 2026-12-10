@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 先检查必需依赖；缺了就打开控制台提示，避免 pythonw 启动后直接闪退看不到原因。
python -c "import numpy, cv2, PIL" >nul 2>nul
if errorlevel 1 (
    echo 检测到缺少必需依赖，先在本窗口安装：
    echo     pip install -r requirements.txt
    echo.
    python main.py
    echo.
    echo 程序已退出，按任意键关闭窗口。
    pause >nul
    exit /b
)
start "" pythonw main.py
