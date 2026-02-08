from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

from .settings import settings


class ConfigError(RuntimeError):
    pass


@dataclass
class ClientConfig:
    client_name: str
    defaults: Dict[str, Any]
    greeting: str
    questions: List[Dict[str, Any]]
    sales_flow: List[Dict[str, Any]]
    objections: Dict[str, str]
    objection_keywords: Dict[str, List[str]]
    n8n_end_webhook_url: str = ""
    n8n_turn_webhook_url: str = ""
    ack_enabled: bool = False
    acknowledgements: List[str] = field(default_factory=list)
    ack_rules: List[Dict[str, Any]] = field(default_factory=list)
    base_prompt: str = ""
    closing_prompt: str = "If you would like to end the call, just say goodbye."

    def render(self, text: str, context: Dict[str, Any]) -> str:
        try:
            return text.format(**context)
        except KeyError:
            return text


class ConfigLoader:
    def __init__(self, config_dir: Path | None = None) -> None:
        self.config_dir = config_dir or settings.client_config_path

    def load(self, client_name: str) -> ClientConfig:
        path = self.config_dir / f"{client_name}.json"
        if not path.exists():
            raise ConfigError(f"Client config not found: {path}")
        raw = json.loads(path.read_text(encoding="utf-8"))

        return ClientConfig(
            client_name=raw.get("client_name", client_name),
            defaults=raw.get("defaults", {}),
            greeting=raw.get("greeting", ""),
            questions=raw.get("questions", []),
            sales_flow=raw.get("sales_flow", []),
            objections=raw.get("objections", {}),
            objection_keywords=raw.get("objection_keywords", {}),
            n8n_end_webhook_url=raw.get("n8n_end_webhook_url", ""),
            n8n_turn_webhook_url=raw.get("n8n_turn_webhook_url", ""),
            ack_enabled=raw.get("ack_enabled", False),
            acknowledgements=raw.get("acknowledgements", []) or [],
            ack_rules=raw.get("ack_rules", []) or [],
            base_prompt=raw.get("base_prompt", ""),
            closing_prompt=raw.get(
                "closing_prompt",
                "If you would like to end the call, just say goodbye.",
            ),
        )


config_loader = ConfigLoader()
