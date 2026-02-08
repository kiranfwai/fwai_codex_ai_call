from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from .config_loader import ClientConfig


@dataclass
class Step:
    step_id: str
    prompt: str
    kind: str  # question or statement


class FlowEngine:
    def __init__(self, config: ClientConfig, context: Dict[str, Any]) -> None:
        self.config = config
        self.context = context
        self.steps = self._build_steps()

    def _build_steps(self) -> List[Step]:
        steps: List[Step] = []
        if self.config.greeting:
            steps.append(Step("greeting", self.config.greeting, "question"))
        for question in self.config.questions:
            steps.append(
                Step(
                    question.get("id", "question"),
                    question.get("prompt", ""),
                    question.get("type", "question"),
                )
            )
        for item in self.config.sales_flow:
            steps.append(
                Step(
                    item.get("id", "sales"),
                    item.get("prompt", ""),
                    item.get("type", "statement"),
                )
            )
        return steps

    def next_prompt(self, start_index: int) -> Tuple[str, str, int]:
        statements: List[str] = []
        index = start_index
        while index < len(self.steps):
            step = self.steps[index]
            rendered = self.config.render(step.prompt, self.context)
            if step.kind == "statement":
                if rendered:
                    statements.append(rendered)
                index += 1
                continue
            prompt = " ".join(statements + [rendered]).strip()
            return prompt, step.step_id, index + 1
        closing = self.config.render(self.config.closing_prompt, self.context)
        prompt = " ".join(statements + [closing]).strip()
        return prompt, "closing", len(self.steps)

    def total_steps(self) -> int:
        return len(self.steps)