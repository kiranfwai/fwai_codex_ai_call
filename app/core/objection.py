from __future__ import annotations

from typing import Dict, List, Optional


GOODBYE_KEYWORDS = [
    "bye",
    "goodbye",
    "see you",
    "take care",
    "thank you bye",
    "thanks bye",
]

POSITIVE_KEYWORDS = [
    "yes",
    "sure",
    "ready",
    "lets do",
    "let us do",
    "start",
    "okay",
]

NEGATIVE_KEYWORDS = [
    "not interested",
    "no",
    "nope",
    "dont want",
    "do not want",
    "stop",
]


def detect_objection(text: str, objection_keywords: Dict[str, List[str]]) -> Optional[str]:
    if not text:
        return None
    lowered = text.lower()
    for key, keywords in objection_keywords.items():
        for kw in keywords:
            if kw in lowered:
                return key
    return None


def is_goodbye(text: str) -> bool:
    lowered = (text or "").lower()
    return any(kw in lowered for kw in GOODBYE_KEYWORDS)


def interest_delta(text: str) -> int:
    lowered = (text or "").lower()
    if any(kw in lowered for kw in POSITIVE_KEYWORDS):
        return 15
    if any(kw in lowered for kw in NEGATIVE_KEYWORDS):
        return -20
    return 0