@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/3] JDrop.exe
py -3.13 -m PyInstaller --noconfirm --workpath build\work --distpath dist "build\JDrop_V4.10.spec" || exit /b 1
echo [2/3] JDropLauncher.exe
py -3.13 -m PyInstaller --noconfirm --workpath build\work_launcher --distpath dist "build\JDropLauncher_V4.10.spec" || exit /b 1
echo [3/3] JDrop_V5.3.1.0_Setup.exe (Inno Setup)
"E:\LANDrop-build-tools\InnoSetup\ISCC.exe" /Q "build\JDrop_V4.10.iss" || exit /b 1
echo BUILD_ALL_OK
echo [check] build self-check
py -3.13 build\selfcheck.py 5.3.1.0 || exit /b 1
echo BUILD_SELFCHECK_OK
exit /b 0
