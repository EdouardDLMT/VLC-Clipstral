@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "PROJECT_DIR="
set /p "PROJECT_DIR="<"%LOCALAPPDATA%\VLC-Clipstral\project-path.txt"
if not defined PROJECT_DIR exit /b 1
"%PROJECT_DIR%\.venv\Scripts\pythonw.exe" "%PROJECT_DIR%\monitor.py" %1
