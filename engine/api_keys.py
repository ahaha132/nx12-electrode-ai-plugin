# -*- coding: utf-8 -*-
r"""API Key 本地保存：固定数据目录 %APPDATA%\NXElectrodeAI\keys.local.json。

按服务商分别存（deepseek/qwen/kimi/glm/openai/custom），切换模型
显示各自的 Key。覆盖更新/重装只换程序目录，这个文件不受影响，
API Key 在「设置」里填一次，软件自动保存到本机数据目录，更新不丢。
Key 只存在本机这个文件里，绝不进安装包/config.json/日志。
"""
import json
import os
from pathlib import Path

APP_DIR_NAME = "NXElectrodeAI"


def keys_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / APP_DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d / "keys.local.json"


def load_keys() -> dict:
    """返回 {provider: key}；文件不存在/损坏返回空 dict。"""
    try:
        data = json.loads(keys_path().read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v).strip() for k, v in data.items() if str(v).strip()}


def save_keys(keys: dict) -> Path:
    """合并保存 {provider: key}；空字符串表示删除该服务商的 Key。"""
    merged = load_keys()
    for provider, key in (keys or {}).items():
        key = (key or "").strip()
        if key:
            merged[str(provider)] = key
        else:
            merged.pop(str(provider), None)
    path = keys_path()
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path


def saved_key(provider: str) -> str:
    return load_keys().get(provider or "", "")


def resolve_key(provider: str, env_names=()) -> str:
    """取 Key：兼容旧版保存方式优先，其次设置里保存到本机数据目录的 Key。"""
    for name in env_names or ():
        if name and os.environ.get(name):
            return os.environ[name]
    return saved_key(provider)
