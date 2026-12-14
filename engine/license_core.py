# -*- coding: utf-8 -*-
"""离线签名卡密验证（Ed25519，纯 Python 验签，软件只带公钥）。

卡密格式: base32( payload + Ed25519签名 ), 分组显示。
payload: 版本1 产品1 天数2(0=永久) 机器哈希6(全0=未绑定) 序列号6 发卡日3(天数偏移)
激活后本地存 license.json: 卡密/激活日/到期日/绑定机器码/上次运行日(防改系统时间)。
"""
import base64
import datetime as dt
import hashlib
import json
import os
import platform
import socket
import struct
from pathlib import Path

# 公钥由发卡工具生成时写入；私钥只在发卡工具本地，绝不进软件包
PUBLIC_KEY_HEX = "c3c580bf66fce3cab0aeca05ec718cdd2ec10e76c0021590b3c317bb2cf6b110"

PRODUCTS = {"WX": 1, "PM": 2, "NX": 3}
PRODUCT_NAMES = {"WX": "微信公众号推文助手", "PM": "PowerMill AI 插件", "NX": "NX 拆电极 AI 插件"}

# ---------- Ed25519 验签 (RFC 8032) ----------
_b = 256
_q = 2 ** 255 - 19
_l = 2 ** 252 + 27742317777372353535851937790883648493
_d = -121665 * pow(121666, _q - 2, _q) % _q
_I = pow(2, (_q - 1) // 4, _q)


def _H(m):
    return hashlib.sha512(m).digest()


def _expmod(b, e, m):
    return pow(b, e, m)


def _inv(x):
    return pow(x, _q - 2, _q)


_d2 = 2 * _d % _q
_By = 4 * _inv(5) % _q
def _xrecover(y):
    xx = (y * y - 1) * _inv(_d * y * y + 1) % _q
    x = pow(xx, (_q + 3) // 8, _q)
    if (x * x - xx) % _q != 0:
        x = (x * _I) % _q
    if x % 2 != 0:
        x = _q - x
    return x
_B = (_xrecover(_By), _By)


def _edwards(P, Q):
    x1, y1 = P
    x2, y2 = Q
    denom = _inv(1 + _d * x1 * x2 * y1 * y2)
    x3 = (x1 * y2 + x2 * y1) * denom % _q
    denom2 = _inv(1 - _d * x1 * x2 * y1 * y2)
    y3 = (y1 * y2 + x1 * x2) * denom2 % _q
    return x3, y3


def _scalarmult(P, e):
    if e == 0:
        return 0, 1
    Q = _scalarmult(P, e // 2)
    Q = _edwards(Q, Q)
    if e & 1:
        Q = _edwards(Q, P)
    return Q


def _decodeint(s):
    return int.from_bytes(s, "little")


def _decodepoint(s):
    y = _decodeint(s) & ((1 << 255) - 1)
    sign = (_decodeint(s) >> 255) & 1
    x = _xrecover(y)
    if x % 2 != sign:
        x = _q - x
    return x, y


def _checkvalid(sig, msg, pk):
    if len(sig) != 64 or len(pk) != 32:
        return False
    R = _decodepoint(sig[:32])
    A = _decodepoint(pk)
    S = _decodeint(sig[32:])
    if S >= _l:
        return False
    h = _decodeint(_H(sig[:32] + pk + msg))
    return _scalarmult(_B, S) == _edwards(R, _scalarmult(A, h))


# ---------- 机器码 ----------
def machine_code() -> str:
    parts = []
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Cryptography") as k:
                parts.append(str(winreg.QueryValueEx(k, "MachineGuid")[0]))
        except Exception:
            pass
        try:
            import ctypes
            serial = ctypes.c_ulong(0)
            ctypes.windll.kernel32.GetVolumeInformationW(
                "C:\\", None, 0, ctypes.byref(serial), None, None, None, 0)
            parts.append(str(serial.value))
        except Exception:
            pass
    parts.append(platform.node() or socket.gethostname())
    parts.append(platform.machine())
    digest = hashlib.sha256("|".join(parts).encode("utf-8", "ignore")).hexdigest().upper()
    raw = digest[:16]
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def _machine_hash(code: str) -> bytes:
    return hashlib.sha256(code.replace("-", "").strip().upper().encode()).digest()[:6]


# ---------- 卡密解析 ----------
def parse_card(card: str):
    """返回 dict 或抛 ValueError(中文原因)。"""
    text = "".join(card.split()).replace("-", "").upper()
    if not text:
        raise ValueError("卡密为空")
    pad = (-len(text)) % 8
    try:
        raw = base64.b32decode(text + "=" * pad)
    except Exception:
        raise ValueError("卡密格式不正确，请检查是否复制完整")
    if len(raw) != 19 + 64:
        raise ValueError("卡密长度不正确，请检查是否复制完整")
    payload, sig = raw[:19], raw[19:]
    pk = bytes.fromhex(PUBLIC_KEY_HEX)
    if not _checkvalid(sig, payload, pk):
        raise ValueError("卡密无效（签名验证失败），请确认卡密来源")
    ver, prod, days = payload[0], payload[1], struct.unpack(">H", payload[2:4])[0]
    if ver != 1:
        raise ValueError("卡密版本不支持，请联系发卡方换新卡")
    code = {v: k for k, v in PRODUCTS.items()}.get(prod)
    if not code:
        raise ValueError("卡密产品标识无效")
    return {"product": code, "days": days, "machine_hash": payload[4:10],
            "serial": payload[10:16].hex().upper()}


def format_card(raw: bytes) -> str:
    text = base64.b32encode(raw).decode().rstrip("=")
    return "-".join(text[i:i + 5] for i in range(0, len(text), 5))


# ---------- 本地授权状态 ----------
def _license_path(app_dir_name: str) -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / app_dir_name
    d.mkdir(parents=True, exist_ok=True)
    return d / "license.json"


def check_license(product: str, app_dir_name: str):
    """返回 (ok, 状态说明, 到期日或None)。"""
    path = _license_path(app_dir_name)
    if not path.exists():
        return False, "尚未激活", None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        info = parse_card(data["card"])
    except Exception:
        return False, "授权文件损坏，请重新激活", None
    if info["product"] != product:
        return False, "授权卡与本产品不符，请重新激活", None
    mc = machine_code()
    if data.get("machine") != mc:
        return False, "授权已绑定其他电脑，请联系发卡方", None
    if info["machine_hash"] != b"\x00" * 6 and info["machine_hash"] != _machine_hash(mc):
        return False, "此卡已绑定其他电脑", None
    today = dt.date.today()
    last = data.get("last_seen")
    if last:
        try:
            if today < dt.date.fromisoformat(last) - dt.timedelta(days=1):
                return False, "检测到系统时间被回拨，请校准时间后重试", None
        except Exception:
            pass
    expiry = data.get("expiry")
    if expiry and today > dt.date.fromisoformat(expiry):
        return False, f"授权已于 {expiry} 到期，请续费后重新激活", expiry
    # 更新 last_seen
    try:
        data["last_seen"] = today.isoformat()
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return True, ("永久授权" if not expiry else f"授权有效期至 {expiry}"), expiry


def activate(card: str, product: str, app_dir_name: str):
    """激活：返回 (ok, 说明)。"""
    try:
        info = parse_card(card)
    except ValueError as e:
        return False, str(e)
    if info["product"] != product:
        return False, f"这是{PRODUCT_NAMES.get(info['product'], info['product'])}的卡密，不能用于{PRODUCT_NAMES[product]}"
    mc = machine_code()
    if info["machine_hash"] != b"\x00" * 6 and info["machine_hash"] != _machine_hash(mc):
        return False, "此卡已绑定其他电脑（机器码不符），请联系发卡方"
    today = dt.date.today()
    expiry = None if info["days"] == 0 else (today + dt.timedelta(days=info["days"])).isoformat()
    data = {"card": "".join(card.split()).upper(), "product": product,
            "machine": mc, "activated": today.isoformat(),
            "expiry": expiry, "last_seen": today.isoformat(),
            "serial": info["serial"]}
    _license_path(app_dir_name).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return True, ("激活成功：永久授权" if not expiry else f"激活成功：有效期至 {expiry}")


def require_license(product: str, app_dir_name: str) -> bool:
    """GUI 入口调用：已授权返回 True；否则弹激活窗口，激活成功 True，取消 False。"""
    ok, msg, _ = check_license(product, app_dir_name)
    if ok:
        return True
    import tkinter as tk
    from tkinter import ttk
    result = {"ok": False}
    root = tk.Tk()
    root.title(f"{PRODUCT_NAMES[product]} - 激活")
    root.geometry("520x300")
    root.resizable(False, False)
    frm = ttk.Frame(root, padding=16)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=msg, foreground="#c0392b").pack(anchor="w", pady=(0, 8))
    ttk.Label(frm, text="本机机器码（发给卖家可生成绑定卡）：").pack(anchor="w")
    mc_var = tk.StringVar(value=machine_code())
    row = ttk.Frame(frm)
    row.pack(fill="x", pady=4)
    ttk.Entry(row, textvariable=mc_var, state="readonly").pack(side="left", fill="x", expand=True)
    ttk.Button(row, text="复制", command=lambda: (root.clipboard_clear(),
               root.clipboard_append(mc_var.get()))).pack(side="left", padx=(6, 0))
    ttk.Label(frm, text="请输入卡密：").pack(anchor="w", pady=(10, 0))
    card_text = tk.Text(frm, height=4, wrap="word")
    card_text.pack(fill="x", pady=4)
    status = ttk.Label(frm, text="", foreground="#c0392b")
    status.pack(anchor="w")

    def do_activate():
        ok2, msg2 = activate(card_text.get("1.0", "end"), product, app_dir_name)
        if ok2:
            result["ok"] = True
            root.destroy()
        else:
            status.config(text=msg2)

    btns = ttk.Frame(frm)
    btns.pack(fill="x", pady=(10, 0))
    ttk.Button(btns, text="激活", command=do_activate).pack(side="right")
    ttk.Button(btns, text="退出", command=root.destroy).pack(side="right", padx=(0, 8))
    root.mainloop()
    return result["ok"]
