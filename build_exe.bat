@echo off
chcp 936 >nul
cd /d %~dp0
rem 在 Windows 上自己打包 exe:需要先装 Python 3.10+(勾选 Add to PATH)
py -3 -m pip install --upgrade pyinstaller
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name NXElectrodeAI ^
  engine\gui.py
echo.
echo 打包完成:dist\NXElectrodeAI.exe
echo 把 config.json 放在 exe 旁边一起用(API Key 在设置里填,只存本机 config.json)。
pause
