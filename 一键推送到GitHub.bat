@echo off
setlocal EnableDelayedExpansion
chcp 936 >nul
cd /d %~dp0
title 一键推送到 GitHub
echo ============================================
echo   NXElectrodeAI 插件 - 一键推送到 GitHub
echo   前提：已在 github.com 建好空的公开仓库
echo ============================================
echo.
if not exist "engine\gui.py" (
  echo [错误] 没找到 engine\gui.py
  echo 请把本文件放进项目根目录（和 engine 文件夹同一层），再双击运行。
  pause
  exit /b 1
)
where git >nul 2>nul
if errorlevel 1 (
  echo [错误] 这台电脑还没装 Git。
  echo 请到 https://git-scm.com 下载安装，一路下一步，装完再双击本文件。
  pause
  exit /b 1
)
set /p GHUSER=请输入你的 GitHub 用户名（直接回车默认 ahaha132）：
if "!GHUSER!"=="" set GHUSER=ahaha132
set /p GHREPO=请输入仓库名（直接回车默认 nx12-electrode-ai-plugin）：
if "!GHREPO!"=="" set GHREPO=nx12-electrode-ai-plugin
echo.
echo 将推送到：https://github.com/!GHUSER!/!GHREPO!
echo.
for /f "delims=" %%i in ('git config --global user.name 2^>nul') do set GITNAME=%%i
if "!GITNAME!"=="" (
  set /p GITNAME=第一次用 Git，请输入你的名字（随便填，如 Reny）：
  git config --global user.name "!GITNAME!"
)
for /f "delims=" %%i in ('git config --global user.email 2^>nul') do set GITEMAIL=%%i
if "!GITEMAIL!"=="" (
  set /p GITEMAIL=请输入你的邮箱（注册 GitHub 用的邮箱）：
  git config --global user.email "!GITEMAIL!"
)
if not exist ".git" git init
git add .
git commit -m "v0.4.1"
git branch -M main
git remote remove origin >nul 2>nul
git remote add origin https://github.com/!GHUSER!/!GHREPO!.git
echo.
echo 正在同步仓库已有的文件（如果仓库里有 README）...
git pull origin main --allow-unrelated-histories --no-edit -X ours >nul 2>nul
echo 正在推送，第一次会弹窗让你登录 GitHub，登一下就行...
git push -u origin main
if errorlevel 1 (
  echo.
  echo [推送失败] 常见原因：仓库还没建、仓库名或用户名填错、登录没完成。
  echo 把上面窗口里的报错截图发我，密钥不用拍。
  pause
  exit /b 1
)
echo.
echo 代码推送成功！
echo.
set /p DOTAG=要不要顺手打 v0.4.1 标签，让 GitHub 自动编译 exe 并发布第一个 Release？(Y/N，直接回车=Y)：
if "!DOTAG!"=="" set DOTAG=Y
if /i "!DOTAG!"=="Y" (
  git tag -f v0.4.1
  git push -f origin v0.4.1
  if errorlevel 1 (
    echo [标签推送失败] 把报错截图发我。
    pause
    exit /b 1
  )
  echo.
  echo 标签已推送。GitHub 正在自动编译，大约几分钟。
  echo 打开仓库页面，点 Actions 看进度，点 Releases 看成品。
)
echo.
echo ============================================
echo   你的软件更新地址（已经写死进软件了）：
echo   https://github.com/!GHUSER!/!GHREPO!/releases/latest/download/version.json
echo ============================================
pause
