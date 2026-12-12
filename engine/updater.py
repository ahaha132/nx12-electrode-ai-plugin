# -*- coding: utf-8 -*-
"""软件自动更新：从 GitHub Releases 拉 version.json，有新版下载校验后替换 exe 重启。"""
import hashlib
import json
import os
import re
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path
from tkinter import messagebox

APP_VERSION = "0.4.1"
EXE_NAME = "NXElectrodeAI.exe"
UPDATE_URL = "https://github.com/ahaha132/nx12-electrode-ai-plugin/releases/latest/download/version.json"


def _vt(v):
    return tuple(int(x) if x.isdigit() else 0
                 for x in re.split(r"[.\-_]", str(v).strip().lstrip("vV"))) or (0,)


def check_update():
    req = urllib.request.Request(UPDATE_URL, headers={"User-Agent": EXE_NAME + "/" + APP_VERSION})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data if _vt(data.get("version", "0")) > _vt(APP_VERSION) and data.get("download_url") else None


def _download(info, dest_dir):
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = info["download_url"].rstrip("/").split("/")[-1] or "update.zip"
    dest = dest_dir / name
    req = urllib.request.Request(info["download_url"], headers={"User-Agent": EXE_NAME + "/" + APP_VERSION})
    with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
    expected = (info.get("sha256") or "").strip().lower()
    if expected and hashlib.sha256(dest.read_bytes()).hexdigest() != expected:
        dest.unlink(missing_ok=True)
        raise RuntimeError("更新包校验失败（SHA256 不一致），已删除，请重新下载")
    return dest


def _install(app, pkg):
    if not getattr(sys, "frozen", False):
        messagebox.showinfo("更新包已下载", f"已下载到：\n{pkg}\n解压覆盖旧文件即可。", parent=app)
        return
    root = Path(sys.executable).resolve().parent
    tmp = root / "update_tmp"
    tmp.mkdir(exist_ok=True)
    try:
        with zipfile.ZipFile(pkg) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(EXE_NAME.lower()))
            new_exe = tmp / (EXE_NAME + ".new")
            new_exe.write_bytes(z.read(name))
    except Exception as e:
        messagebox.showwarning("更新失败", f"更新包里没找到 {EXE_NAME}：{e}", parent=app)
        return
    current = Path(sys.executable).resolve()
    bat = tmp / "apply_update.bat"
    bat.write_text("@echo off\r\ntimeout /t 2 /nobreak >nul\r\n"
                   f'copy /y "{new_exe}" "{current}" >nul\r\n'
                   f'start "" "{current}"\r\ndel "%~f0"\r\n', encoding="gbk")
    os.startfile(str(bat))
    app.destroy()


def check_for_update(app, silent=False):
    """silent=True 启动时静默检查；手动点按钮时给结果提示。"""
    def work():
        try:
            info = check_update()
        except Exception as e:
            if not silent:
                app.after(0, lambda: messagebox.showwarning(
                    "检查更新失败", f"拉不到更新信息：{e}", parent=app))
            return
        if not info:
            if not silent:
                app.after(0, lambda: messagebox.showinfo(
                    "检查更新", f"已经是最新版 v{APP_VERSION}。", parent=app))
            return
        app.after(0, lambda: _offer(app, info))
    threading.Thread(target=work, daemon=True).start()


def _offer(app, info):
    notes = info.get("notes") or ""
    if not messagebox.askyesno(
            "有新版本",
            f"发现新版本 v{info['version']}（当前 v{APP_VERSION}）。\n"
            + (f"\n{notes}\n" if notes else "")
            + "\n现在下载并自动更新？更新后软件会自动重启，配置和密钥不会丢。",
            parent=app):
        return
    def work():
        try:
            root = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) \
                else Path(__file__).resolve().parent.parent
            pkg = _download(info, root / "update_tmp")
            app.after(0, lambda: _install(app, pkg))
        except Exception as e:
            app.after(0, lambda: messagebox.showwarning("更新失败", str(e), parent=app))
    threading.Thread(target=work, daemon=True).start()
