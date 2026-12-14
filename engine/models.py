"""Selectable LLM providers for the electrode plugin.

All presets speak the OpenAI-compatible /chat/completions protocol, so one
client code path serves every provider. Model names change over time, so the
GUI keeps the model field editable. API keys are stored per provider in
%APPDATA%\\NXElectrodeAI\\keys.local.json (fixed data dir, survives
overwrite updates). Keys are never
sent anywhere except the chosen provider, and never enter the package.
"""
import os

PROVIDERS = [
    {
        "id": "deepseek",
        "key_url": "https://platform.deepseek.com/api_keys",
        "label": "DeepSeek(填 API Key)",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-v4-pro",
        "models": ["deepseek-v4-pro", "deepseek-flash"],
        "needs_key": True,
        "api_key_env": "DEEPSEEK_API_KEY",
        "note": "默认 V4 Pro 旗舰款;deepseek-flash 更快更便宜。旧名 deepseek-chat 已退役。",
    },
    {
        "id": "qwen",
        "key_url": "https://bailian.console.aliyun.com/",
        "label": "通义千问 Qwen(填 API Key)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen3-plus",
        "models": ["qwen3-max", "qwen3-plus", "qwen3-flash", "qwen-plus"],
        "needs_key": True,
        "api_key_env": "DASHSCOPE_API_KEY",
        "note": "阿里云百炼,中文和指令遵循稳定。",
    },
    {
        "id": "kimi",
        "key_url": "https://platform.moonshot.cn/console/api-keys",
        "label": "Kimi (Moonshot)(填 API Key)",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "kimi-k2.6",
        "models": ["kimi-k3", "kimi-k2.6", "kimi-k2.7-code", "moonshot-v1-32k"],
        "needs_key": True,
        "api_key_env": "MOONSHOT_API_KEY",
        "note": "长上下文,适合把整份电极清单发给它分析。",
    },
    {
        "id": "glm",
        "key_url": "https://open.bigmodel.cn/usercenter/apikeys",
        "label": "智谱 GLM(填 API Key)",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-5.3-flash",
        "models": ["glm-5.4", "glm-5.3", "glm-5.3-flash", "glm-4.7-flash"],
        "needs_key": True,
        "api_key_env": "ZHIPUAI_API_KEY",
        "note": "默认 5.3-Flash 性价比档;glm-4.7-flash 有免费档。",
    },
    {
        "id": "openai",
        "key_url": "https://platform.openai.com/api-keys",
        "label": "OpenAI(填 API Key)",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-5.6-terra",
        "models": ["gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-4o-mini"],
        "needs_key": True,
        "api_key_env": "OPENAI_API_KEY",
        "note": "通用能力强,需要能访问 OpenAI 的网络。",
    },
    {
        "id": "local_rules",
        "label": "本地规则(无需 Key)",
        "base_url": "",
        "model": "",
        "models": [],
        "needs_key": False,
        "api_key_env": "",
        "note": "离线可用,不用大模型。只在没填 Key 时兜底。",
    },
    {
        "id": "ollama",
        "label": "Ollama 本地模型(无需 Key)",
        "base_url": "http://localhost:11434/v1",
        "model": "qwen2.5",
        "models": ["qwen2.5", "llama3.2", "deepseek-r1"],
        "needs_key": False,
        "api_key_env": "",
        "note": "完全本地运行,图纸信息不出电脑。需先装 Ollama 并拉模型。",
    },
    {
        "id": "custom",
        "label": "自定义(OpenAI 兼容接口)",
        "base_url": "",
        "model": "",
        "models": [],
        "needs_key": True,
        "api_key_env": "AI_ELECTRODE_API_KEY",
        "note": "填任意兼容 /chat/completions 的服务地址和模型名。",
    },
]


def provider_by_id(pid):
    for p in PROVIDERS:
        if p["id"] == pid:
            return p
    return PROVIDERS[0]


def resolve_llm_config(saved):
    """Merge saved user choice over the preset. Returns dict for the client.

    API Key 在「设置」里填一次，自动保存到本机数据目录
    %APPDATA%\\NXElectrodeAI\\keys.local.json（按服务商分开），更新不丢；
    旧版保存方式仍兼容读取。
    """
    saved = saved or {}
    preset = provider_by_id(saved.get("provider", "deepseek"))
    key = ""
    for env in (preset.get("api_key_env", ""), "AI_ELECTRODE_API_KEY"):
        if env and os.environ.get(env):
            key = os.environ[env]
            break
    if not key:
        try:
            import api_keys
            key = api_keys.saved_key(preset["id"])
        except Exception:
            key = ""
    if not key:
        key = saved.get("api_key") or ""
    return {
        "provider": preset["id"],
        "label": preset["label"],
        "base_url": saved.get("base_url") or preset["base_url"],
        "model": saved.get("model") or preset["model"],
        "api_key": key,
        "needs_key": preset["needs_key"],
        "key_url": preset.get("key_url", ""),
    }
