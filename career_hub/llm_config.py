"""对话模型配置：用户可配置，密钥只落本机、不进 git。

优先级：环境变量 > 本机配置文件（data/llm_config.json）> 默认值。
默认面向国产 OpenAI 兼容 API（DeepSeek），也支持通义 / 智谱 / Kimi / 任意兼容端点。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = ROOT / "data" / "llm_config.json"

PROVIDERS: dict[str, dict[str, str]] = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "docs": "https://platform.deepseek.com/api_keys",
    },
    "qwen": {
        "label": "通义千问（DashScope）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "docs": "https://bailian.console.aliyun.com/",
    },
    "glm": {
        "label": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-plus",
        "docs": "https://open.bigmodel.cn/",
    },
    "moonshot": {
        "label": "Kimi（Moonshot）",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "docs": "https://platform.moonshot.cn/",
    },
    "custom": {
        "label": "自定义 OpenAI 兼容",
        "base_url": "",
        "model": "",
        "docs": "",
    },
}

ENV_KEYS = {
    "provider": "CAREER_HUB_LLM_PROVIDER",
    "base_url": "CAREER_HUB_LLM_BASE_URL",
    "model": "CAREER_HUB_LLM_MODEL",
    "api_key": "CAREER_HUB_LLM_API_KEY",
}


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "deepseek"
    base_url: str = PROVIDERS["deepseek"]["base_url"]
    model: str = PROVIDERS["deepseek"]["model"]
    api_key: str = ""
    temperature: float = 0.2
    timeout: float = 90.0

    @property
    def is_ready(self) -> bool:
        return bool(self.api_key.strip() and self.base_url.strip() and self.model.strip())

    def public_dict(self) -> dict[str, Any]:
        """返回给前端的配置（密钥只回显掩码，不返回明文）。"""
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "has_api_key": bool(self.api_key.strip()),
            "api_key_mask": _mask(self.api_key),
            "temperature": self.temperature,
            "timeout": self.timeout,
            "ready": self.is_ready,
            "source": "env" if os.environ.get(ENV_KEYS["api_key"]) else "file",
            "providers": {
                k: {"label": v["label"], "base_url": v["base_url"], "model": v["model"], "docs": v["docs"]}
                for k, v in PROVIDERS.items()
            },
        }


def _mask(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return key[:4] + "*" * min(8, len(key) - 8) + key[-4:]


def load_config(path: Path | None = None) -> LLMConfig:
    cfg = LLMConfig()
    data = _read_json(path or DEFAULT_CONFIG_PATH)
    if data:
        provider = str(data.get("provider") or cfg.provider)
        preset = PROVIDERS.get(provider, PROVIDERS["custom"])
        cfg = replace(
            cfg,
            provider=provider if provider in PROVIDERS else "custom",
            base_url=str(data.get("base_url") or preset["base_url"]),
            model=str(data.get("model") or preset["model"]),
            api_key=str(data.get("api_key") or ""),
            temperature=_safe_float(data.get("temperature"), cfg.temperature, 0.0, 1.0),
            timeout=_safe_float(data.get("timeout"), cfg.timeout, 10.0, 300.0),
        )
    for field, env in ENV_KEYS.items():
        val = os.environ.get(env)
        if val:
            cfg = replace(cfg, **{field: val})
    return cfg


def save_config(patch: dict[str, Any], path: Path | None = None) -> LLMConfig:
    """更新本机配置；patch 中省略 api_key 或传空字符串时保留原密钥。"""
    p = path or DEFAULT_CONFIG_PATH
    current = load_config(p)
    data = _read_json(p)
    if "provider" in patch and patch["provider"] in PROVIDERS:
        preset = PROVIDERS[patch["provider"]]
        data["provider"] = patch["provider"]
        data["base_url"] = preset["base_url"]
        data["model"] = preset["model"]
    elif "provider" in patch:
        data["provider"] = "custom"
    for field in ("base_url", "model", "api_key"):
        val = patch.get(field)
        if isinstance(val, str) and val.strip():
            data[field] = val.strip()
    for field, lo, hi in (("temperature", 0.0, 1.0), ("timeout", 10.0, 300.0)):
        if field in patch and patch[field] is not None:
            data[field] = _safe_float(patch[field], getattr(current, field), lo, hi)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return load_config(p)


def clear_api_key(path: Path | None = None) -> LLMConfig:
    p = path or DEFAULT_CONFIG_PATH
    data = _read_json(p)
    data.pop("api_key", None)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return load_config(p)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _safe_float(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        return min(hi, max(lo, float(value)))
    except (TypeError, ValueError):
        return default
