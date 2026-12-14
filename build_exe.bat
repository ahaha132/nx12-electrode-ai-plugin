@echo off
chcp 65001 >nul
cd /d %~dp0
rem 在 Windows 上自己编译 exe：需要装 Python 3.12（勾选 Add to PATH）
rem onedir 模式（不要改回 onefile：onefile + 覆盖更新会报
rem Failed to load Python DLL _MEI...python312.dll）
py -3 -m pip install --upgrade pyinstaller
py -3 -m PyInstaller --noconfirm --clean --onedir --windowed --collect-all tkinter ^
  --name NXElectrodeAI ^
  --hidden-import updater ^
  --hidden-import ui_helpers ^
  --hidden-import license_core --hidden-import api_keys ^
  --paths engine ^
  engine\gui.py
echo.
echo 编译完成：dist\NXElectrodeAI\NXElectrodeAI.exe
echo 整个 dist\NXElectrodeAI 文件夹要一起用，不能只拷 exe。
echo API Key 在设置里填，存 %%APPDATA%%\NXElectrodeAI\keys.local.json，不进安装包。
echo 要打 Setup 安装包：先把 dist\NXElectrodeAI 的内容拷到 stage\NXElectrodeAI，
echo 再装 NSIS 后运行 makensis /DVERSION=1.0.1 installer.nsi
pause

rem 注意: _internal 里必须有 zlib1.dll(tcl86t.dll 的依赖),缺了真 Windows 上打开就报 _tkinter DLL load failed;打包后检查 dist 里 _internal\zlib1.dll 是否存在。
