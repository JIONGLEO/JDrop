@echo off
chcp 65001 >nul
cd /d "%~dp0"
py -3.13 -m PyInstaller --noconfirm --workpath build\work --distpath dist "build\JDrop（原局域网传输助手）_V4.8.2.spec"
exit /b %errorlevel%
