"""NX12 AI 自动拆电极 panel v1.0.1.

Layout: left = model/requirement + electrode parameters,
right = electrode table + AI chat, bottom = status bar.
LLM provider / API key live in the Settings dialog (top-right button),
not in a big tab.
"""
import json
import os
import queue
import threading
import sys
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

import api_keys
import license_core
import ui_helpers
import updater
from electrode_ai import (Params, build_checklist, chat_reply, llm_chat,
                          llm_params, llm_test,
                          load_stl, parse_requirement, plan_electrodes,
                          report_csv, summarize)
from models import PROVIDERS, provider_by_id, resolve_llm_config

if getattr(sys, "frozen", False):  # PyInstaller .exe: config beside the exe
    HOME = os.path.dirname(os.path.abspath(sys.executable))
else:
    HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

COLUMNS = [
    ("name", "名称", 55), ("type", "类型", 80), ("dir", "方向", 50),
    ("center", "中心 X/Y/Z", 140), ("stock", "备料 X×Y×Z", 105),
    ("base", "基准台", 95), ("gap_r", "粗公火花位", 75),
    ("gap_f", "精公火花位", 75), ("qty", "粗/精", 50),
    ("note", "备注", 130),
]
EDITABLE = {"gap_r": "spark_gap_rough", "gap_f": "spark_gap_fine"}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"NX12 AI 自动拆电极 v{updater.APP_VERSION}")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(1280, max(920, sw - 80))}x{min(820, max(620, sh - 100))}")
        self.minsize(920, 620)  # 铁律: 最小尺寸下主按钮仍在底部操作栏可见
        self._jobs = queue.Queue()
        self._cancel = threading.Event()
        self._busy = False
        self.faces, self.electrodes = [], []
        self.config = {}
        cfg = os.path.join(HOME, "config.json")
        if os.path.exists(cfg):
            with open(cfg, encoding="utf-8") as f:
                self.config = json.load(f)
        self.params = parse_requirement(self.config.get("requirement", ""), Params())
        self.model_file = tk.StringVar(value="未载入模型(NX 内运行则分析当前零件)")
        self.status = tk.StringVar(value="就绪")
        self._style()
        self._build_statusbar()   # 先占底部: 状态栏
        self._build_actionbar()   # 再占底部: 主操作栏(永远可见)
        self._build_topbar()
        self._build_main()
        self.after(100, self._poll_jobs)
        self._refresh_table()
        self._say("AI", "载入 STL 预览,或直接写要求点「AI 拆分」。"
                        "大模型和 API Key 在右上角「设置」里。")
        ui_helpers.install_context_menus(self)
        ui_helpers.restore_window(self, "nx-electrode")
        self.after(1500, lambda: updater.check_for_update(self, silent=True))

    def _style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", font=("Microsoft YaHei UI", 10))
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 14, "bold"),
                        foreground="#1f6fb2")
        style.configure("Head.TLabel", font=("Microsoft YaHei UI", 10, "bold"),
                        foreground="#1f6fb2")
        style.configure("TLabelframe.Label", font=("Microsoft YaHei UI", 10, "bold"),
                        foreground="#1f6fb2")
        style.configure("Treeview", rowheight=28, font=("Microsoft YaHei UI", 10))
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 10, "bold"),
                        background="#e8f0f7")
        style.configure("TButton", padding=(12, 7))
        style.configure("TEntry", padding=4)
        style.configure("TCombobox", padding=4)
        style.configure("Accent.TButton", font=("Microsoft YaHei UI", 11, "bold"),
                        foreground="white", background="#1f6fb2", padding=(14, 9))
        style.map("Accent.TButton", background=[("active", "#185a91")])

    # ------------------------------------------------- 底部操作栏/后台任务
    def _build_actionbar(self):
        bar = ttk.Frame(self, padding=(10, 6))
        bar.pack(fill="x", side="bottom")
        self.btn_plan = ttk.Button(bar, text="AI 拆分", style="Accent.TButton",
                                   command=self.replan)
        self.btn_plan.pack(side="left")
        ttk.Button(bar, text="按参数重新拆分",
                   command=self.replan_from_fields).pack(side="left", padx=8)
        ttk.Button(bar, text="检查清单", command=self.show_checklist).pack(side="left")
        ttk.Button(bar, text="导出计划+报告", command=self.export).pack(side="left", padx=8)
        self.btn_cancel = ttk.Button(bar, text="取消", command=self._cancel_job,
                                     state="disabled")
        self.btn_cancel.pack(side="right")
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=180)
        self.progress.pack(side="right", padx=10)

    def _run_bg(self, label, work, done):
        """长任务后台线程: 主界面只显示进度; 取消后丢弃结果。"""
        if self._busy:
            self.status.set("已有任务在跑,先等它完成或点取消")
            return
        self._busy = True
        self._cancel.clear()
        self.status.set(label + "…")
        self.progress.start(12)
        self.btn_cancel.configure(state="normal")

        def runner():
            try:
                result = work()
                self._jobs.put(("ok", label, result, done))
            except Exception as e:  # 回退本地规则在 work 内处理,这里兜底
                self._jobs.put(("err", label, e, done))
        threading.Thread(target=runner, daemon=True).start()

    def _cancel_job(self):
        self._cancel.set()
        self.status.set("已取消,结果将丢弃")

    def _poll_jobs(self):
        try:
            while True:
                kind, label, result, done = self._jobs.get_nowait()
                self._busy = False
                self.progress.stop()
                self.btn_cancel.configure(state="disabled")
                if self._cancel.is_set():
                    self.status.set(f"{label}已取消")
                elif kind == "err":
                    self.status.set(f"{label}失败:{result}")
                else:
                    done(result)
        except queue.Empty:
            pass
        self.after(100, self._poll_jobs)

    def show_checklist(self):
        win = tk.Toplevel(self)
        win.title("拆电极检查清单(全课校准)")
        win.geometry("720x560")
        win.minsize(520, 400)
        txt = tk.Text(win, wrap="word")
        bar = ttk.Scrollbar(win, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=bar.set)
        txt.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        txt.insert("1.0", "\n".join("- " + x for x in build_checklist(self.electrodes)))
        txt.configure(state="disabled")
        ttk.Button(win, text="关闭", command=win.destroy).pack(side="bottom", pady=6)

    # ------------------------------------------------------------------ top
    def _build_topbar(self):
        bar = ttk.Frame(self, padding=(10, 8))
        bar.pack(fill="x")
        ttk.Label(bar, text="NX12 AI 自动拆电极", style="Title.TLabel").pack(side="left")
        self.llm_label = tk.StringVar()
        self._refresh_llm_label()
        ttk.Label(bar, textvariable=self.llm_label).pack(side="left", padx=14)
        ui_helpers.tooltip(
            ttk.Button(bar, text="⚙ 设置", command=self.open_settings),
            "选择大模型、填 API Key").pack(side="right")
        ui_helpers.tooltip(
            ttk.Button(bar, text="检查更新",
                       command=lambda: updater.check_for_update(self)),
            "从 GitHub 检查新版本，有更新会弹窗").pack(side="right", padx=(0, 8))

    def _refresh_llm_label(self):
        cfg = resolve_llm_config(self.config.get("llm", {}))
        state = "已填 Key" if cfg["api_key"] else ("未填 Key" if cfg["needs_key"] else "无需 Key")
        self.llm_label.set(f"大模型: {cfg['model'] or cfg['label']} · {state}")

    def _build_statusbar(self):
        ttk.Label(self, textvariable=self.status, relief="sunken",
                  anchor="w", padding=(8, 3)).pack(fill="x", side="bottom")

    # ----------------------------------------------------------------- main
    def _build_main(self):
        main = ttk.Frame(self, padding=(10, 0, 10, 8))
        main.pack(fill="both", expand=True)
        holder = ttk.Frame(main, width=316)
        holder.pack(side="left", fill="y", padx=(0, 10))
        holder.pack_propagate(False)
        canvas = tk.Canvas(holder, width=300, highlightthickness=0)
        vbar = ttk.Scrollbar(holder, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        vbar.pack(side="right", fill="y")
        left = ttk.Frame(canvas, width=296)
        win_id = canvas.create_window((0, 0), window=left, anchor="nw")
        left.bind("<Configure>", lambda _e: canvas.configure(
            scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(
            int(-e.delta / 120), "units") if e.widget.winfo_toplevel() is self else None)
        right = ttk.Frame(main)
        right.pack(side="left", fill="both", expand=True)
        self._build_left(left)
        self._build_right(right)

    def _section(self, parent, title):
        frame = ttk.LabelFrame(parent, text=title, padding=8)
        frame.pack(fill="x", pady=(0, 10))
        return frame

    def _build_left(self, left):
        sec = self._section(left, "模型与要求")
        ttk.Label(sec, textvariable=self.model_file, wraplength=270).pack(anchor="w")
        ttk.Button(sec, text="载入 STL 预览", command=self.load).pack(
            fill="x", pady=6)
        ttk.Label(sec, text="拆分要求(中文)").pack(anchor="w")
        self.req = tk.StringVar(value=self.config.get(
            "requirement", "石墨,一粗一精,标准,基准台10,校表位5,直身位3,延伸0.8"))
        ttk.Entry(sec, textvariable=self.req).pack(fill="x", pady=(2, 6))
        ttk.Label(sec, wraplength=270,
                  text="写好要求后点底部「AI 拆分」。顺序:胶位外→胶位→骨位→清角。"
                  ).pack(anchor="w")

        sec = self._section(left, "电极参数")
        self.fields = {}
        rows = [
            ("material", "材料", "combo", ["石墨", "紫铜"]),
            ("product_type", "产品类型", "combo",
             ["标准", "精密外观", "机壳玩具", "小件镜面", "大模深腔"]),
            ("spark_gap_rough", "粗公火花位", "entry", None),
            ("spark_gap_fine", "精公火花位", "entry", None),
            ("rough_qty", "粗公数量", "entry", None),
            ("fine_qty", "精公数量", "entry", None),
            ("base_height", "基准台高", "entry", None),
            ("datum_margin", "校表位单边", "entry", None),
            ("straight_wall", "直身位", "entry", None),
            ("extension", "模口延伸", "entry", None),
            ("max_electrode_xy", "最大电极 XY", "entry", None),
        ]
        for key, label, kind, values in rows:
            row = ttk.Frame(sec)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=label, width=12).pack(side="left")
            var = tk.StringVar(value=str(getattr(self.params, key)))
            if kind == "combo":
                ttk.Combobox(row, textvariable=var, values=values,
                             state="readonly").pack(side="left", fill="x", expand=True)
            else:
                ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True)
            self.fields[key] = var
        ttk.Label(sec, wraplength=270,
                  text="改完参数点底部「按参数重新拆分」。"
                  ).pack(anchor="w", pady=(8, 0))
        ttk.Label(sec, wraplength=270,
                  text="双击表格火花位可改单个电极。"
                  ).pack(anchor="w", pady=(6, 0))

    def _build_right(self, right):
        ttk.Label(right, text="电极清单", style="Head.TLabel").pack(anchor="w")
        wrap = ttk.Frame(right)
        wrap.pack(fill="both", expand=True, pady=(4, 8))
        self.tree = ttk.Treeview(wrap, columns=[c[0] for c in COLUMNS],
                                 show="headings", height=12)
        for key, title, width in COLUMNS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, minwidth=width, stretch=False, anchor="center")
        self.tree.column("note", anchor="w")
        ybar = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        xbar = ttk.Scrollbar(wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        xbar.grid(row=1, column=0, sticky="ew")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.tree.bind("<Double-1>", self._edit_cell)

        ttk.Label(right, text="AI 对话", style="Head.TLabel").pack(anchor="w")
        self.chat_out = tk.Text(right, wrap="word", height=5, state="disabled")
        self.chat_out.pack(fill="both", expand=True, pady=(4, 6))
        row = ttk.Frame(right)
        row.pack(fill="x")
        self.chat_in = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.chat_in)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _e: self.send())
        ttk.Button(row, text="发送", command=self.send).pack(side="left", padx=6)

    # --------------------------------------------------------------- actions
    def load(self):
        path = filedialog.askopenfilename(filetypes=[("STL", "*.stl")])
        if not path:
            return
        def work():
            return load_stl(path)
        def done(faces):
            self.faces = faces
            self.model_file.set(os.path.basename(path) + f"({len(faces)} 个面)")
            self.replan()
        self._run_bg("载入模型", work, done)

    def llm_cfg(self):
        return resolve_llm_config(self.config.get("llm", {}))

    def _sync_fields(self):
        for key, var in self.fields.items():
            var.set(str(getattr(self.params, key)))

    def _params_from_fields(self):
        p = Params(**{**self.params.__dict__})
        for key, var in self.fields.items():
            raw = var.get().strip()
            try:
                setattr(p, key, type(getattr(p, key))(raw))
            except (ValueError, TypeError):
                pass
        return p.clamped()

    def replan(self):
        base = parse_requirement(self.req.get(), self.params)
        cfg, req_text, faces = self.llm_cfg(), self.req.get(), list(self.faces)
        def work():
            params, note = base, "已用本地规则拆分"
            if cfg["needs_key"] and not cfg["api_key"]:
                note = "未填 API Key,已用本地规则拆分(设置里可填 Key)"
            elif cfg["provider"] != "local_rules":
                try:
                    p = llm_params(req_text, cfg, base)
                    if p:
                        params = p
                    note = f"已用 {cfg['model']} 规划(参数经本地校验限幅)"
                except Exception as e:
                    note = f"大模型调用失败,已回退本地规则:{e}"
            return params, plan_electrodes(faces, params), note
        def done(result):
            self.params, self.electrodes, note = result
            self._sync_fields(); self._refresh_table()
            self.status.set(note + (f";拆成 {len(self.electrodes)} 个电极"
                                    if self.electrodes else ";载入 STL 或在 NX 里分析零件"))
        self._run_bg("AI 拆分", work, done)

    def replan_from_fields(self):
        params, faces = self._params_from_fields(), list(self.faces)
        def work():
            return params, plan_electrodes(faces, params)
        def done(result):
            self.params, self.electrodes = result
            self._sync_fields(); self._refresh_table()
            self.status.set(f"已按参数拆分,共 {len(self.electrodes)} 个电极")
        self._run_bg("按参数拆分", work, done)

    def _finish_plan(self):
        self.electrodes = plan_electrodes(self.faces, self.params)
        self._sync_fields()
        self._refresh_table()
        if self.electrodes:
            self.status.set(
                f"拆成 {len(self.electrodes)} 个电极,"
                f"粗公 {sum(e.rough_qty for e in self.electrodes)} / "
                f"精公 {sum(e.fine_qty for e in self.electrodes)}")
        elif not self.faces:
            self.status.set("参数已更新。载入 STL 预览,或在 NX12 里运行插件分析零件。")

    def _refresh_table(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        for e in self.electrodes:
            self.tree.insert("", "end", iid=e.name, values=(
                e.name, e.electrode_type, e.direction,
                f"{e.center[0]:.1f} / {e.center[1]:.1f} / {e.center[2]:.1f}",
                f"{e.stock_size[0]:.0f}×{e.stock_size[1]:.0f}×{e.stock_size[2]:.0f}",
                f"{e.base_size[0]:.0f}×{e.base_size[1]:.0f}×{e.base_size[2]:.0f}",
                e.spark_gap_rough, e.spark_gap_fine,
                f"{e.rough_qty}/{e.fine_qty}", "; ".join(e.warnings)))

    def _edit_cell(self, event):
        item = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        if not item or not col:
            return
        key = COLUMNS[int(col[1:]) - 1][0]
        if key not in EDITABLE:
            return
        x, y, w, h = self.tree.bbox(item, col)
        var = tk.StringVar(value=str(self.tree.set(item, key)))
        entry = ttk.Entry(self.tree, textvariable=var)
        entry.place(x=x, y=y, width=w, height=h)
        entry.focus_set()
        entry.select_range(0, "end")

        def commit(_e=None):
            try:
                value = float(var.get())
            except ValueError:
                entry.destroy()
                return
            for e in self.electrodes:
                if e.name == item:
                    setattr(e, EDITABLE[key], value)
            self.tree.set(item, key, value)
            self.status.set(f"{item} 已更新,导出报告会带新数值")
            entry.destroy()

        entry.bind("<Return>", commit)
        entry.bind("<FocusOut>", commit)
        entry.bind("<Escape>", lambda _e: entry.destroy())

    def export(self):
        if not self.electrodes:
            self._finish_plan()
        with open(os.path.join(HOME, "plan.json"), "w", encoding="utf-8") as f:
            json.dump(summarize(self.faces, self.electrodes, self.params),
                      f, ensure_ascii=False, indent=2)
        with open(os.path.join(HOME, "AI_Electrode_Report.csv"), "w",
                  encoding="utf-8-sig") as f:
            f.write(report_csv(self.electrodes))
        with open(os.path.join(HOME, "检查清单.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join("- " + x for x in build_checklist(self.electrodes)))
        self.config["requirement"] = self.req.get()
        self._save_config()
        self.status.set("已导出 plan.json 和 AI_Electrode_Report.csv")
        messagebox.showinfo("导出", "plan.json、报告、检查清单.txt 已更新。")

    # ------------------------------------------------------------------ chat
    def _say(self, who, text):
        self.chat_out.config(state="normal")
        self.chat_out.insert("end", f"{who}: {text}\n")
        self.chat_out.config(state="disabled")
        self.chat_out.see("end")

    def send(self):
        text = self.chat_in.get().strip()
        if not text:
            return
        self.chat_in.set("")
        self._say("你", text)
        reply, new = chat_reply(text, self.faces, self.electrodes, self.params)
        if new:
            self.params = new
            self._finish_plan()
            self._say("AI", reply + f" 重新拆分后共 {len(self.electrodes)} 个电极。")
            return
        cfg = self.llm_cfg()
        if cfg["needs_key"] and not cfg["api_key"]:
            self._say("AI", "还没填 API Key,右上角「设置」里填。先用本地规则回答:")
            self._say("AI", reply)
            return
        if cfg["provider"] != "local_rules":
            summary = report_csv(self.electrodes) if self.electrodes else ""
            def work():
                try:
                    return llm_chat(text, cfg, summary)
                except Exception as e:
                    return f"(大模型调用失败:{e},改用本地规则)\nAI: {reply}"
            self._run_bg("大模型思考", work, lambda r: self._say("AI", r))
            return
        self._say("AI", reply)

    # -------------------------------------------------------------- settings
    def open_settings(self):
        SettingsDialog(self)

    def _save_config(self):
        # API Key 只存 %APPDATA%\\NXElectrodeAI\\keys.local.json，
        # 绝不写进程序目录 config.json（防随包外发、更新也不丢）
        cfg = json.loads(json.dumps(self.config))
        if isinstance(cfg.get("llm"), dict):
            cfg["llm"].pop("api_key", None)
        with open(os.path.join(HOME, "config.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)


class SettingsDialog(tk.Toplevel):
    """LLM provider + API key + NX options. Small dialog, not a main tab."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("设置")
        self.geometry("540x560")
        self.minsize(480, 520)
        self.resizable(True, True)
        self.transient(app)
        self.grab_set()

        saved = app.config.get("llm", {})
        preset = provider_by_id(saved.get("provider", "deepseek"))
        # 各服务商 Key 分开记：从固定数据目录读；旧版 config 里的
        # api_key 作为该服务商的初始值迁移进来
        self.keys = api_keys.load_keys()
        if saved.get("api_key") and not self.keys.get(preset["id"]):
            self.keys[preset["id"]] = saved["api_key"]
        self._current_id = preset["id"]
        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="大模型(API Key)", style="Head.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

        ttk.Label(frame, text="服务商").grid(row=1, column=0, sticky="w", pady=5)
        self.provider_var = tk.StringVar(value=preset["label"])
        combo = ttk.Combobox(frame, textvariable=self.provider_var, width=38,
                             state="readonly",
                             values=[p["label"] for p in PROVIDERS])
        combo.grid(row=1, column=1, sticky="w", pady=5)
        combo.bind("<<ComboboxSelected>>", self._provider_changed)

        self.note = tk.StringVar(value=preset["note"])
        ttk.Label(frame, textvariable=self.note, wraplength=380).grid(
            row=2, column=1, sticky="w", pady=2)

        ttk.Label(frame, text="模型名").grid(row=3, column=0, sticky="w", pady=5)
        self.model_var = tk.StringVar(value=saved.get("model") or preset["model"])
        self.model_box = ttk.Combobox(frame, textvariable=self.model_var, width=38,
                                      values=preset.get("models", []))
        self.model_box.grid(row=3, column=1, sticky="w", pady=5)

        ttk.Label(frame, text="接口地址").grid(row=4, column=0, sticky="w", pady=5)
        self.url_var = tk.StringVar(value=saved.get("base_url") or preset["base_url"])
        ttk.Entry(frame, textvariable=self.url_var, width=40).grid(
            row=4, column=1, sticky="w", pady=5)

        ttk.Label(frame, text="API Key").grid(row=5, column=0, sticky="w", pady=5)
        self.key_var = tk.StringVar(value=self.keys.get(preset["id"], ""))
        self.key_entry = ttk.Entry(frame, textvariable=self.key_var,
                                   width=40, show="*")
        self.key_entry.grid(row=5, column=1, sticky="w", pady=5)
        if not preset["needs_key"]:
            self.key_entry.configure(state="disabled")
        self.key_hint = tk.StringVar(value=self._key_hint(preset))
        ttk.Label(frame, textvariable=self.key_hint, wraplength=460).grid(
            row=6, column=0, columnspan=2, sticky="w", pady=2)

        row = ttk.Frame(frame)
        row.grid(row=7, column=1, sticky="w", pady=8)
        ttk.Button(row, text="去官网获取 Key", command=self._open_key_page).pack(side="left")
        ttk.Button(row, text="测试连接", command=self._test).pack(side="left", padx=8)

        ttk.Separator(frame).grid(row=8, column=0, columnspan=2, sticky="ew", pady=10)
        ttk.Label(frame, text="NX 选项", style="Head.TLabel").grid(
            row=9, column=0, columnspan=2, sticky="w")
        self.extract_var = tk.BooleanVar(
            value=bool(app.config.get("experimental_extract_face", False)))
        ttk.Checkbutton(frame, text="实验性抽面(在 NX 内尝试抽取电极面)",
                        variable=self.extract_var).grid(
            row=10, column=0, columnspan=2, sticky="w", pady=6)

        ttk.Label(frame, wraplength=460, text=(
            "把官网申请的 Key 粘贴到 API Key 框(右键可粘贴)点保存,填一次"
            "长期有效,覆盖更新不用重填。各家 Key 分开存,切换服务商自动"
            "显示对应的。")
        ).grid(row=11, column=0, columnspan=2, sticky="w", pady=6)

        row = ttk.Frame(frame)
        row.grid(row=12, column=1, sticky="e", pady=10)
        ttk.Button(row, text="取消", command=self.destroy).pack(side="left", padx=8)
        ttk.Button(row, text="保存", style="Accent.TButton",
                   command=self._save).pack(side="left")
        ui_helpers.install_context_menus(self)  # Key 框右键剪切/复制/粘贴/全选

    def _preset(self):
        for p in PROVIDERS:
            if p["label"] == self.provider_var.get():
                return p
        return PROVIDERS[0]

    def _key_hint(self, preset):
        if not preset["needs_key"]:
            return "这个选项不需要 API Key。"
        return ("API Key 在「设置」里填一次即可,软件自动保存到本机数据目录 "
                "%APPDATA%\\NXElectrodeAI,更新不丢、不用重填。")

    def _provider_changed(self, _event=None):
        # 先暂存当前服务商的 Key,再显示新服务商自己的 Key
        old = provider_by_id(self._current_id)
        if old["needs_key"]:
            self.keys[old["id"]] = self.key_var.get().strip()
        preset = self._preset()
        self._current_id = preset["id"]
        self.key_var.set(self.keys.get(preset["id"], ""))
        self.key_entry.configure(
            state="normal" if preset["needs_key"] else "disabled")
        self.key_hint.set(self._key_hint(preset))
        self.note.set(preset["note"])
        self.model_var.set(preset["model"])
        self.model_box.configure(values=preset.get("models", []))
        self.url_var.set(preset["base_url"])

    def _open_key_page(self):
        url = self._preset().get("key_url", "")
        if url:
            webbrowser.open(url)
        else:
            messagebox.showinfo("API Key", "这个选项不需要 Key。", parent=self)

    def _collect(self):
        preset = self._preset()
        if preset["needs_key"]:
            self.keys[preset["id"]] = self.key_var.get().strip()
        api_keys.save_keys(self.keys)  # Key 存固定数据目录,不进 config
        self.keys = api_keys.load_keys()
        self.app.config["llm"] = {
            "provider": preset["id"],
            "model": self.model_var.get().strip(),
            "base_url": self.url_var.get().strip(),
        }
        self.app.config["experimental_extract_face"] = bool(self.extract_var.get())

    def _test(self):
        self._collect()
        cfg = self.app.llm_cfg()
        if cfg["provider"] == "local_rules":
            messagebox.showinfo("设置", "当前是本地规则,不需要联网。", parent=self)
            return
        if cfg["needs_key"] and not cfg["api_key"]:
            messagebox.showwarning("设置", "先填 API Key 再测试。", parent=self)
            return
        try:
            messagebox.showinfo("设置", f"连接成功,模型回复:{llm_test(cfg)}",
                                parent=self)
        except Exception as e:
            messagebox.showwarning("设置", f"连接失败:{e}", parent=self)

    def _save(self):
        self._collect()
        self.app._save_config()
        self.app._refresh_llm_label()
        self.app.status.set("设置已保存")
        self.destroy()


if __name__ == "__main__":
    import sys as _sys
    if "--check-update-bg" in _sys.argv:
        updater.background_check()  # 计划任务后台查新版，不开主界面、不查卡密
    else:
        _app = App()
        _app.withdraw()  # 先建界面不显示，本地卡密校验通过再亮出来

        def _cloud_result(ok, msg):
            def _show():
                if ok:
                    _app.status.set(msg)  # 断网宽限等提示，不打扰操作
                else:
                    messagebox.showerror("卡密校验", msg, parent=_app)
                    _app.destroy()
            _app.after(0, _show)

        if license_core.require_license("NX", "NXElectrodeAI",
                                        on_cloud_result=_cloud_result):
            _app.deiconify()
            _app.mainloop()
        else:
            _app.destroy()
    # 未激活/过期且取消激活：直接退出，不进主界面
