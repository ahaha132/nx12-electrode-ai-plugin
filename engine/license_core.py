# -*- coding: utf-8 -*-
"""卡密验证：云端卡（新）+ 离线签名卡（旧，兼容）。

云端卡：服务器随机卡号（WX-XXXX-XXXX-XXXX-XXXX），激活/定期校验走
云端卡密服务（license-server/，与微信中转同机 8788 端口），可禁用/解绑。
校验结果本地缓存：24 小时内不重复联网；断网宽限 7 天（距上次云端
校验成功），超期未联网才拦截，避免断网误伤。
离线签名卡：Ed25519 验签（纯 Python，软件只带公钥），格式
base32(payload+签名)。未导入云端的旧卡继续离线可用；已导入云端的
旧卡以云端状态为准（禁用/到期/绑机），联网查不到/断网时按离线结果放行。
激活后本地存 license.json: 卡密/模式/激活日/到期日/绑定机器码/
上次运行日(防改系统时间)/上次云端校验成功日。
"""
import base64
import datetime as dt
import hashlib
import json
import os
import platform
import socket
import struct
import urllib.error
import urllib.request
from pathlib import Path

# 云端卡密服务地址（仁哥华为云，与微信中转同机）；环境变量可覆盖，
# 设为 off 表示纯离线（测试/应急）。注：当前 HTTP，卡密明文传输，
# 有域名后应上 HTTPS（见 license-server/README-license.md）。
LICENSE_SERVER_URL = os.environ.get(
    "LICENSE_SERVER_URL", "http://139.159.230.171:8788").rstrip("/")
CLOUD_RECHECK_HOURS = 24      # 云端校验缓存：一天最多联网查一次
CLOUD_OFFLINE_GRACE_DAYS = 7  # 断网宽限：距上次云端成功校验 7 天内放行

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


# ---------- 云端卡密 ----------
class _CloudDown(Exception):
    """云端连不上（断网/服务器不可达），与卡密本身无效区分。"""


def _cloud_enabled() -> bool:
    return LICENSE_SERVER_URL.lower() not in ("", "off", "none")


def _is_cloud_card(card: str) -> bool:
    """云端卡短（产品2+16位）；离线签名卡很长（约130位）。"""
    return len("".join(card.split()).replace("-", "")) <= 32


def _cloud_call(path: str, card: str, product: str, machine: str) -> dict:
    """返回服务器 JSON；连不上抛 _CloudDown。服务器明确拒绝也返回 JSON
    （ok=False, code, msg），由调用方决定拦截还是离线兼容。"""
    req = urllib.request.Request(
        LICENSE_SERVER_URL + path,
        data=json.dumps({"card": "".join(card.split()).upper(),
                         "product": product, "machine": machine}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            raise _CloudDown(str(e.code))
    except Exception as e:
        raise _CloudDown(type(e).__name__)


# ---------- 本地授权状态 ----------
def _license_path(app_dir_name: str) -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / app_dir_name
    d.mkdir(parents=True, exist_ok=True)
    return d / "license.json"


def _save_license(app_dir_name, data):
    _license_path(app_dir_name).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _cloud_recheck(data, product, mc, today):
    """到期联网复查。返回 (ok, 说明, expiry) 或 None 表示无需/无法判定按本地结果。
    云端明确拒绝（禁用/到期/绑机/不存在的云端卡）拦截；断网走宽限期。"""
    if not _cloud_enabled():
        return None
    last_ok = data.get("last_cloud_ok")
    if last_ok:
        try:
            age = today - dt.date.fromisoformat(last_ok)
            if age < dt.timedelta(hours=CLOUD_RECHECK_HOURS):
                return None  # 一天内查过，不重复联网
        except Exception:
            age = None
    else:
        age = None
    try:
        r = _cloud_call("/license/verify", data["card"], product, mc)
    except _CloudDown:
        if data.get("mode") == "cloud":
            if age is not None and age.days <= CLOUD_OFFLINE_GRACE_DAYS:
                return True, (f"云端暂时连不上，离线宽限中"
                              f"（{CLOUD_OFFLINE_GRACE_DAYS} 天内联网一次即可）"), data.get("expiry")
            return False, ("云端卡密需要联网校验：已超过 "
                           f"{CLOUD_OFFLINE_GRACE_DAYS} 天未成功联网，"
                           "请连上网络后重试（卡密本身未失效）"), data.get("expiry")
        return None  # 旧离线卡断网按离线结果放行
    if r.get("ok"):
        data["expiry"] = r.get("expiry")
        data["last_cloud_ok"] = today.isoformat()
        return True, r.get("msg") or "授权有效", data["expiry"]
    if data.get("mode") != "cloud" and r.get("code") == "not_found":
        return None  # 未导入云端的旧离线卡，继续离线兼容
    return False, r.get("msg") or "云端校验未通过，请联系发卡方", data.get("expiry")


def check_license(product: str, app_dir_name: str, allow_cloud: bool = True):
    """返回 (ok, 状态说明, 到期日或None)。云端卡定期联网复查（带缓存/宽限）。
    allow_cloud=False 只做本地校验（启动不卡 UI，云端复查走后台）。"""
    path = _license_path(app_dir_name)
    if not path.exists():
        return False, "尚未激活", None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        card = data["card"]
    except Exception:
        return False, "授权文件损坏，请重新激活", None
    if data.get("product") not in (None, product):
        return False, "授权卡与本产品不符，请重新激活", None
    mc = machine_code()
    if data.get("machine") != mc:
        return False, "授权已绑定其他电脑，请联系发卡方", None
    if data.get("mode") != "cloud":
        # 旧离线卡：本地验签
        try:
            info = parse_card(card)
        except Exception:
            return False, "授权文件损坏，请重新激活", None
        if info["product"] != product:
            return False, "授权卡与本产品不符，请重新激活", None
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
    cloud = _cloud_recheck(data, product, mc, today) if allow_cloud else None
    if cloud is not None:
        ok, msg, expiry = cloud
        if ok:
            data["last_seen"] = today.isoformat()
            try:
                _save_license(app_dir_name, data)
            except Exception:
                pass
        return ok, msg, expiry
    try:
        data["last_seen"] = today.isoformat()
        _save_license(app_dir_name, data)
    except Exception:
        pass
    return True, ("永久授权" if not expiry else f"授权有效期至 {expiry}"), expiry


def activate(card: str, product: str, app_dir_name: str):
    """激活：返回 (ok, 说明)。短卡走云端，长卡先离线验签（旧卡兼容），
    已导入云端的旧卡以云端状态为准。"""
    mc = machine_code()
    today = dt.date.today()
    if _is_cloud_card(card):
        if not _cloud_enabled():
            return False, "云端卡密服务未配置，请联系发卡方"
        try:
            r = _cloud_call("/license/activate", card, product, mc)
        except _CloudDown:
            return False, ("连不上云端卡密服务器，无法激活。"
                           "请检查网络后重试（激活需要联网一次）")
        if not r.get("ok"):
            return False, r.get("msg") or "激活失败，请联系发卡方"
        expiry = r.get("expiry")
        _save_license(app_dir_name, {
            "card": "".join(card.split()).upper(), "product": product,
            "machine": mc, "activated": today.isoformat(), "expiry": expiry,
            "last_seen": today.isoformat(), "last_cloud_ok": today.isoformat(),
            "mode": "cloud"})
        return True, ("激活成功：永久授权" if not expiry
                      else f"激活成功：有效期至 {expiry}")
    # 旧离线签名卡
    try:
        info = parse_card(card)
    except ValueError as e:
        return False, str(e)
    if info["product"] != product:
        return False, f"这是{PRODUCT_NAMES.get(info['product'], info['product'])}的卡密，不能用于{PRODUCT_NAMES[product]}"
    if info["machine_hash"] != b"\x00" * 6 and info["machine_hash"] != _machine_hash(mc):
        return False, "此卡已绑定其他电脑（机器码不符），请联系发卡方"
    expiry = None if info["days"] == 0 else (today + dt.timedelta(days=info["days"])).isoformat()
    last_cloud_ok = None
    if _cloud_enabled():
        # 已导入云端的旧卡：云端说了算（禁用/绑机/到期）；查不到/断网离线放行
        try:
            r = _cloud_call("/license/activate", card, product, mc)
            if r.get("ok"):
                expiry = r.get("expiry")
                last_cloud_ok = today.isoformat()
            elif r.get("code") != "not_found":
                return False, r.get("msg") or "云端校验未通过，请联系发卡方"
        except _CloudDown:
            pass
    _save_license(app_dir_name, {
        "card": "".join(card.split()).upper(), "product": product,
        "machine": mc, "activated": today.isoformat(), "expiry": expiry,
        "last_seen": today.isoformat(), "last_cloud_ok": last_cloud_ok,
        "mode": "offline", "serial": info["serial"]})
    return True, ("激活成功：永久授权" if not expiry else f"激活成功：有效期至 {expiry}")


def _background_cloud_check(product, app_dir_name, on_result):
    """启动后台云端复查：本地已放行，联网结果回调 on_result(ok,msg)。
    云端明确拒绝（禁用/到期/绑机/超宽限未联网）ok=False，GUI 应提示并退出；
    断网宽限内 ok=True 带提示。无需复查（24h缓存/旧卡未导入）不回调。"""
    import threading

    def work():
        try:
            data = json.loads(_license_path(app_dir_name).read_text(encoding="utf-8"))
        except Exception:
            return
        r = _cloud_recheck(data, product, machine_code(), dt.date.today())
        if r is None:
            return
        ok, msg, _ = r
        if ok:
            data["last_seen"] = dt.date.today().isoformat()
            try:
                _save_license(app_dir_name, data)
            except Exception:
                pass
        if on_result:
            on_result(ok, msg)
    threading.Thread(target=work, daemon=True).start()


def require_license(product: str, app_dir_name: str, on_cloud_result=None) -> bool:
    """GUI 入口调用：本地校验通过立即返回 True（云端复查后台跑，结果走
    on_cloud_result 回调，不卡启动）；否则弹激活窗口，激活成功 True，取消 False。"""
    ok, msg, _ = check_license(product, app_dir_name, allow_cloud=False)
    if ok:
        _background_cloud_check(product, app_dir_name, on_cloud_result)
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

    btns = ttk.Frame(frm)
    btns.pack(fill="x", pady=(10, 0))
    act_btn = ttk.Button(btns, text="激活")
    act_btn.pack(side="right")

    def do_activate():
        # 云端激活要联网，放后台线程，界面显示进度不假死
        import threading
        card = card_text.get("1.0", "end")
        act_btn.config(state="disabled", text="验证中…")
        status.config(text="正在连接云端验证卡密…", foreground="#555555")

        def work():
            ok2, msg2 = activate(card, product, app_dir_name)

            def done():
                if ok2:
                    result["ok"] = True
                    root.destroy()
                else:
                    act_btn.config(state="normal", text="激活")
                    status.config(text=msg2, foreground="#c0392b")
            root.after(0, done)
        threading.Thread(target=work, daemon=True).start()
    act_btn.config(command=do_activate)
    ttk.Button(btns, text="退出", command=root.destroy).pack(side="right", padx=(0, 8))
    root.mainloop()
    return result["ok"]
