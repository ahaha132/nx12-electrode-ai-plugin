# -*- coding: utf-8 -*-
"""界面人性化小工具：右键菜单、悬停提示、记住窗口大小位置。"""
import json
import os
import sys
import tkinter as tk


def home_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def install_context_menus(root):
    """所有输入框/文本框右键：剪切、复制、粘贴、全选。"""
    def show(event):
        w = event.widget
        w.focus_set()
        menu = tk.Menu(w, tearoff=0)
        menu.add_command(label="剪切", accelerator="Ctrl+X",
                         command=lambda: w.event_generate("<<Cut>>"))
        menu.add_command(label="复制", accelerator="Ctrl+C",
                         command=lambda: w.event_generate("<<Copy>>"))
        menu.add_command(label="粘贴", accelerator="Ctrl+V",
                         command=lambda: w.event_generate("<<Paste>>"))
        menu.add_separator()
        menu.add_command(label="全选", accelerator="Ctrl+A",
                         command=lambda: _select_all(w))
        menu.tk_popup(event.x_root, event.y_root)
        return "break"
    for cls in ("TEntry", "Entry", "Text"):
        root.bind_class(cls, "<Button-3>", show)
        root.bind_class(cls, "<Control-Button-1>", show)


def _select_all(w):
    try:
        w.selection_range(0, "end")
        w.icursor("end")
    except tk.TclError:
        w.tag_add("sel", "1.0", "end-1c")
        w.mark_set("insert", "1.0")


class ToolTip:
    """鼠标悬停在控件上时显示一句说明。"""
    def __init__(self, widget, text):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _event=None):
        if self.tip or not self.text:
            return
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tk.Label(tw, text=self.text, justify="left", background="#ffffe0",
                 foreground="#333333", relief="solid", borderwidth=1,
                 font=("Microsoft YaHei UI", 9), padx=8, pady=4).pack()

    def _hide(self, _event=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


def tooltip(widget, text):
    ToolTip(widget, text)
    return widget


def restore_window(root, name):
    """恢复上次的窗口大小位置；关闭时自动保存。"""
    path = os.path.join(home_dir(), "window_state.json")
    try:
        with open(path, encoding="utf-8") as f:
            geo = json.load(f).get(name)
        if geo:
            # 恢复位置钳制在屏幕内, 尺寸不小于最小尺寸
            import re
            m = re.match(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", geo)
            if m:
                w, h, x, y = (int(m.group(i)) for i in range(1, 5))
                sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
                w, h = max(920, min(w, sw)), max(620, min(h, sh))
                x = max(0, min(x, sw - w)); y = max(0, min(y, sh - h))
                geo = f"{w}x{h}+{x}+{y}"
            root.geometry(geo)
    except Exception:
        pass

    def save(_event=None):
        try:
            data = {}
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
            data[name] = root.geometry()
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except Exception:
            pass
    root.bind("<Destroy>", save)
