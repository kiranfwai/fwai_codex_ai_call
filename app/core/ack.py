from __future__ import annotations

from typing import Dict, List

from .config_loader import ClientConfig


def select_ack(answer_text: str, config: ClientConfig, context: Dict[str, str], step_index: int) -> str:
    if not config.ack_enabled:
        return ""
    lowered = (answer_text or "").lower()
    for rule in config.ack_rules:
        keywords = [kw.lower() for kw in rule.get("keywords", [])]
        if any(kw in lowered for kw in keywords):
            response = rule.get("response", "")
            return config.render(response, context).strip()
    if not config.acknowledgements:
        return ""
    index = step_index % len(config.acknowledgements)
    return config.render(config.acknowledgements[index], context).strip()


def build_ack_combinations(
    config: ClientConfig,
    context: Dict[str, str],
    question_prompts: List[str],
) -> List[str]:
    if not config.ack_enabled:
        return []
    ack_prompts = [config.render(text, context) for text in config.acknowledgements]
    for rule in config.ack_rules:
        response = rule.get("response", "")
        if response:
            ack_prompts.append(config.render(response, context))
    ack_prompts = [a.strip() for a in ack_prompts if a and a.strip()]
    combinations: List[str] = []
    for ack in ack_prompts:
        for question in question_prompts:
            if question:
                combinations.append(f"{ack} {question}".strip())
    return combinations