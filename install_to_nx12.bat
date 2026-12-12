@echo off
chcp 936 >nul
cd /d %~dp0
set AI_ELECTRODE_HOME=%~dp0

if not exist config.json copy config.example.json config.json >nul

if defined UGII_USER_DIR (
  echo 检测到 UGII_USER_DIR=%UGII_USER_DIR%
  if not exist "%UGII_USER_DIR%\startup" mkdir "%UGII_USER_DIR%\startup"
  if not exist "%UGII_USER_DIR%\application" mkdir "%UGII_USER_DIR%\application"
  copy /y nx12\startup\ai_electrode.men "%UGII_USER_DIR%\startup\" >nul
  copy /y nx12\application\AI_Electrode_NX12.py "%UGII_USER_DIR%\application\" >nul
  echo 已安装菜单和插件脚本。重启 NX12 后菜单栏会出现「AI拆电极」。
  echo 注意: 脚本需要找到本目录的 engine 文件夹,请保持本目录不要移动,
  echo 或在系统环境变量里设置 AI_ELECTRODE_HOME=%~dp0
) else (
  echo 没有检测到 UGII_USER_DIR,未修改任何 NX 系统文件。
  echo 两种用法:
  echo   1. 直接用: NX12 里按 Ctrl+U,选择 nx12\application\AI_Electrode_NX12.py
  echo   2. 装菜单: 先设置环境变量 UGII_USER_DIR 指向你的 NX 用户目录,
  echo      再重新运行本脚本。
)
pause
