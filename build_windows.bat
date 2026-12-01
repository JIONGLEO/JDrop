@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/3] JDrop.exe
py -3.13 -m PyInstaller --noconfirm --workpath build\work --distpath dist "build\JDrop_V4.8.3.spec" || exit /b 1
echo [2/3] JDropLauncher.exe
py -3.13 -m PyInstaller --noconfirm --workpath build\work_launcher --distpath dist "build\JDropLauncher_V4.8.3.spec" || exit /b 1
echo [3/3] JDrop_V4.8.3_Setup.exe
py -3.13 -m PyInstaller --noconfirm --workpath build\work_setup --distpath dist "build\JDropSetup_V4.8.3.spec" || exit /b 1
echo BUILD_ALL_OK
exit /b 0
