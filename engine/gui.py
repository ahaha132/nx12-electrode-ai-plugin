"""NX12 AI 自动拆电极 panel v0.4.1.

Layout: left = model/requirement + electrode parameters,
right = electrode table + AI chat, bottom = status bar.
LLM provider / API key live in the Settings dialog (top-right button),
not in a big tab.
"""
import json
import os
import sys
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

import ui_helpers
import updater
from electrode_ai import (Params, chat_reply, llm_chat, llm_params, llm_test,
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
        self.title("NX12 AI 自动拆电极 v0.4.1")
        self.geometry("1180x760")
        self.minsize(980, 600)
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
        self._build_topbar()
        self._build_main()
        self._build_statusbar()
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
        ui_helpers.tooltip(
            ttk.Button(bar, text="导出计划+报告", command=self.export),
            "把电极清单导出成 CSV 和报告").pack(side="right", padx=8)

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
        left = ttk.Frame(main, width=300)
        left.pack(side="left", fill="y", padx=(0, 10))
        left.pack_propagate(False)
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
        ttk.Button(sec, text="AI 拆分", style="Accent.TButton",
                   command=self.replan).pack(fill="x")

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
        ttk.Button(sec, text="按参数重新拆分",
                   command=self.replan_from_fields).pack(fill="x", pady=(8, 0))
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
            self.tree.column(key, width=width, anchor="center")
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
        self.chat_out = tk.Text(right, wrap="word", height=7, state="disabled")
        self.chat_out.pack(fill="x", pady=(4, 6))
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
        self.faces = load_stl(path)
        self.model_file.set(os.path.basename(path) + f"({len(self.faces)} 个面)")
        self.replan()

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
        self.params = parse_requirement(self.req.get(), self.params)
        cfg = self.llm_cfg()
        if cfg["needs_key"] and not cfg["api_key"]:
            self.status.set("未填 API Key,已用本地规则拆分(设置里可填 Key)")
        elif cfg["provider"] != "local_rules":
            try:
                p = llm_params(self.req.get(), cfg, self.params)
                if p:
                    self.params = p
                self.status.set(f"已用 {cfg['model']} 规划")
            except Exception as e:
                self.status.set(f"大模型调用失败,已用本地规则:{e}")
        self._finish_plan()

    def replan_from_fields(self):
        self.params = self._params_from_fields()
        self.status.set("已按参数区数值拆分")
        self._finish_plan()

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
        self.config["requirement"] = self.req.get()
        self._save_config()
        self.status.set("已导出 plan.json 和 AI_Electrode_Report.csv")
        messagebox.showinfo("导出", "plan.json、报告和 config.json 已更新。")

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
            try:
                summary = report_csv(self.electrodes) if self.electrodes else ""
                self._say("AI", llm_chat(text, cfg, summary))
                return
            except Exception as e:
                self._say("AI", f"(大模型调用失败:{e},改用本地规则)")
        self._say("AI", reply)

    # -------------------------------------------------------------- settings
    def open_settings(self):
        SettingsDialog(self)

    def _save_config(self):
        with open(os.path.join(HOME, "config.json"), "w", encoding="utf-8") as f:
            json.dump(self.config, f, ensure_ascii=False, indent=2)


class SettingsDialog(tk.Toplevel):
    """LLM provider + API key + NX options. Small dialog, not a main tab."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("设置")
        self.geometry("520x510")
        self.resizable(False, False)
        self.transient(app)
        self.grab_set()

        saved = app.config.get("llm", {})
        preset = provider_by_id(saved.get("provider", "deepseek"))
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
        self.key_var = tk.StringVar(value=saved.get("api_key", ""))
        ttk.Entry(frame, textvariable=self.key_var, width=40, show="*").grid(
            row=5, column=1, sticky="w", pady=5)

        row = ttk.Frame(frame)
        row.grid(row=6, column=1, sticky="w", pady=8)
        ttk.Button(row, text="去官网获取 Key", command=self._open_key_page).pack(side="left")
        ttk.Button(row, text="测试连接", command=self._test).pack(side="left", padx=8)

        ttk.Separator(frame).grid(row=7, column=0, columnspan=2, sticky="ew", pady=10)
        ttk.Label(frame, text="NX 选项", style="Head.TLabel").grid(
            row=8, column=0, columnspan=2, sticky="w")
        self.extract_var = tk.BooleanVar(
            value=bool(app.config.get("experimental_extract_face", False)))
        ttk.Checkbutton(frame, text="实验性抽面(在 NX 内尝试抽取电极面)",
                        variable=self.extract_var).grid(
            row=9, column=0, columnspan=2, sticky="w", pady=6)

        ttk.Label(frame, wraplength=460, text=(
            "Key 只保存在本机 config.json,也可以放环境变量 "
            "AI_ELECTRODE_API_KEY。不要把填了 Key 的插件包发给别人。")
        ).grid(row=10, column=0, columnspan=2, sticky="w", pady=6)

        row = ttk.Frame(frame)
        row.grid(row=11, column=1, sticky="e", pady=10)
        ttk.Button(row, text="取消", command=self.destroy).pack(side="left", padx=8)
        ttk.Button(row, text="保存", style="Accent.TButton",
                   command=self._save).pack(side="left")

    def _preset(self):
        for p in PROVIDERS:
            if p["label"] == self.provider_var.get():
                return p
        return PROVIDERS[0]

    def _provider_changed(self, _event=None):
        preset = self._preset()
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
        self.app.config["llm"] = {
            "provider": preset["id"],
            "model": self.model_var.get().strip(),
            "base_url": self.url_var.get().strip(),
            "api_key": self.key_var.get().strip(),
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
    App().mainloop()
