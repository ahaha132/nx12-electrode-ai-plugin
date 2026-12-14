# -*- coding: utf-8 -*-
"""软件自动更新：从 GitHub Releases 拉 version.json，下载 Setup 安装包静默安装。

旧路线（PyInstaller onefile + bat copy 覆盖运行中的 exe）会因为 onefile
解压的临时目录 _MEIxxxx 在进程退出时被删、而新 exe 又抢先启动，导致
「Failed to load Python DLL _MEI...\\python312.dll」。新路线改为 onedir +
NSIS 安装包：下载到 %TEMP%，校验大小/SHA256 后由 bat 等本进程退出，
再静默运行 Setup（/S）装到 %LOCALAPPDATA%\\Programs\\NXElectrodeAI，
最后启动新版。config.json 不被覆盖；API Key/卡密在 %APPDATA%\\NXElectrodeAI，更新不受影响。
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from tkinter import messagebox

APP_VERSION = "1.0.0"
EXE_NAME = "NXElectrodeAI.exe"
UPDATE_URL = "https://github.com/ahaha132/nx12-electrode-ai-plugin/releases/latest/download/version.json"
INSTALL_DIR = r"%LOCALAPPDATA%\Programs\NXElectrodeAI"


def _vt(v):
    return tuple(int(x) if x.isdigit() else 0
                 for x in re.split(r"[.\-_]", str(v).strip().lstrip("vV"))) or (0,)


def check_update():
    req = urllib.request.Request(UPDATE_URL, headers={"User-Agent": EXE_NAME + "/" + APP_VERSION})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    if _vt(data.get("version", "0")) <= _vt(APP_VERSION):
        return None
    if not (data.get("setup_url") or data.get("download_url")):
        return None
    return data


def _setup_spec(info):
    """只接受安装包：setup_url 优先，否则 download_url 必须是 .exe。

    返回 (url, sha256, size)；只有 zip 等非安装包时抛中文错误，
    提示手动下载 Setup，不要再走解压覆盖运行中 exe 的旧路线。
    """
    url = (info.get("setup_url") or "").strip()
    if url:
        sha = (info.get("setup_sha256") or info.get("sha256") or "").strip().lower()
        size = info.get("setup_size") or info.get("size")
    else:
        url = (info.get("download_url") or "").strip()
        sha = (info.get("sha256") or "").strip().lower()
        size = info.get("size")
    path = urllib.parse.urlparse(url).path.lower()
    if not url or not path.endswith(".exe"):
        raise RuntimeError(
            "这个版本没有提供 Setup 安装包（只有压缩包），不能自动更新。\n"
            "请到 GitHub Releases 页面手动下载 "
            "NXElectrodeAI-vX.Y.Z-Setup.exe 安装一次，之后就能自动更新了。")
    try:
        size = int(size) if size else None
    except (TypeError, ValueError):
        size = None
    return url, sha, size


def _download_once(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": EXE_NAME + "/" + APP_VERSION})
    h = hashlib.sha256()
    total = 0
    with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            total += len(chunk)
    return total, h.hexdigest()


def _download(info, dest_dir=None):
    """下载安装包到 %TEMP%\\NXElectrodeAI-update，校验大小与 SHA256。

    校验不符自动重下一次；仍失败删掉文件并抛明确的中文错误。
    """
    url, expected_sha, expected_size = _setup_spec(info)
    if dest_dir is None:
        dest_dir = Path(tempfile.gettempdir()) / "NXElectrodeAI-update"
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = urllib.parse.unquote(url.rstrip("/").split("/")[-1].split("?")[0])
    if not name.lower().endswith(".exe") or "/" in name or "\\" in name:
        name = "NXElectrodeAI-Setup.exe"
    dest = dest_dir / name
    last_error = None
    for _attempt in range(2):
        try:
            size, sha = _download_once(url, dest)
        except Exception as e:
            dest.unlink(missing_ok=True)
            raise RuntimeError(f"下载更新安装包失败：{e}\n请检查网络后重试，"
                               "或到 GitHub Releases 页面手动下载 Setup 安装。") from e
        if expected_size and size != expected_size:
            last_error = (f"更新安装包大小不对（应为 {expected_size} 字节，"
                          f"实际 {size} 字节），可能下载不完整。")
        elif expected_sha and sha != expected_sha:
            last_error = "更新安装包校验失败（SHA256 不一致），文件可能损坏或被篡改。"
        else:
            return dest
        dest.unlink(missing_ok=True)
    raise RuntimeError(last_error + "\n已自动重新下载一次仍不通过，损坏文件已删除。"
                       "请稍后重试，或到 GitHub Releases 页面手动下载 Setup 安装。")


def _write_install_bat(setup, current_exe, pid, bat_path):
    """生成安装 bat：等当前进程退出 → 静默安装 → 启动新版 → 自删。"""
    installed_exe = INSTALL_DIR + "\\" + EXE_NAME
    lines = [
        "@echo off",
        "set /a n=0",
        ":wait_exit",
        f'tasklist /FI "PID eq {int(pid)}" 2>nul | find /I "{EXE_NAME}" >nul',
        "if errorlevel 1 goto exited",
        "set /a n+=1",
        "if %n% geq 120 goto exited",
        "timeout /t 1 /nobreak >nul",
        "goto wait_exit",
        ":exited",
        f'"{setup}" /S',
        f'if exist "{installed_exe}" (',
        f'  start "" "{installed_exe}"',
        ") else (",
        f'  start "" "{current_exe}"',
        ")",
        'del "%~f0"',
        "",
    ]
    encoding = "mbcs" if os.name == "nt" else "utf-8"
    Path(bat_path).write_text("\r\n".join(lines), encoding=encoding, errors="replace")
    return Path(bat_path)


def _install(app, setup):
    if not getattr(sys, "frozen", False):
        messagebox.showinfo(
            "更新包已下载",
            f"已下载到：\n{setup}\n\n当前是源码运行方式，不会自动安装，"
            "请手动双击这个 Setup 安装包安装新版。",
            parent=app)
        return
    current = Path(sys.executable).resolve()
    bat = Path(setup).parent / "apply_update.bat"
    _write_install_bat(setup, current, os.getpid(), bat)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | \
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(["cmd.exe", "/c", str(bat)],
                     creationflags=flags, close_fds=True)
    try:
        app.destroy()
    finally:
        os._exit(0)


def check_for_update(app, silent=False):
    """silent=True 启动时静默检查；手动点按钮时给结果提示。"""
    def work():
        try:
            info = check_update()
        except Exception:
            # 拉不到更新信息就是最新版
            if not silent:
                app.after(0, lambda: messagebox.showinfo(
                    "检查更新", f"已经是最新版 v{APP_VERSION}。", parent=app))
            return
        if not info:
            if not silent:
                app.after(0, lambda: messagebox.showinfo(
                    "检查更新", f"已经是最新版 v{APP_VERSION}。", parent=app))
            return
        app.after(0, lambda: _offer(app, info, silent=silent))
    threading.Thread(target=work, daemon=True).start()


def _offer(app, info, silent=False):
    try:
        _setup_spec(info)
    except RuntimeError as e:
        # 只有压缩包、没有安装包：手动检查时明确报错，启动静默检查不打扰
        if not silent:
            messagebox.showwarning("无法自动更新", str(e), parent=app)
        return
    notes = info.get("notes") or ""
    if not messagebox.askyesno(
            "有新版本",
            f"发现新版本 v{info['version']}（当前 v{APP_VERSION}）。\n"
            + (f"\n{notes}\n" if notes else "")
            + "\n现在下载并自动更新？会下载 Setup 安装包校验后静默安装，"
              "软件自动重启，配置和密钥不会丢。",
            parent=app):
        return
    def work():
        try:
            setup = _download(info)
            app.after(0, lambda: _install(app, setup))
        except Exception as e:
            app.after(0, lambda: messagebox.showwarning("更新失败", str(e), parent=app))
    threading.Thread(target=work, daemon=True).start()


def background_check():
    """计划任务后台查新版（--check-update-bg）：不用打开软件。

    安装时建两个计划任务（每天 10:00 + 每次登录）调用本函数；
    有新版弹窗问是否下载安装，没新版/拉不到信息就静默退出。
    """
    try:
        info = check_update()
    except Exception:
        return
    if not info:
        return
    import ctypes
    notes = info.get("notes") or ""
    answer = ctypes.windll.user32.MessageBoxW(
        0,
        f"NX12 AI 自动拆电极有新版本 v{info['version']}（当前 v{APP_VERSION}）。\n"
        + (f"{notes}\n" if notes else "")
        + "\n现在下载并安装？配置和密钥不会丢。",
        "NX12 AI 自动拆电极有新版本", 0x04 | 0x40)
    if answer != 6:  # IDYES
        return
    try:
        setup = _download(info)
    except Exception as e:
        ctypes.windll.user32.MessageBoxW(0, str(e), "更新失败", 0x30)
        return
    subprocess.run([str(setup), "/S"], check=False)
    installed = Path(os.path.expandvars(INSTALL_DIR)) / EXE_NAME
    if installed.exists():
        subprocess.Popen([str(installed)])
