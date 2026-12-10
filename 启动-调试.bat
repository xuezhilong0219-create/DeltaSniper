@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 调试启动：保留控制台，报错和日志都能看到；缺依赖时也不会闪退。
python main.py %*
echo.
echo 程序已退出，按任意键关闭窗口。
pause >nul
