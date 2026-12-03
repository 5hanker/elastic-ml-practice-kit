from __future__ import annotations

import re
from datetime import datetime

TOKEN_RE = re.compile(r"[a-z0-9_./-]+", re.IGNORECASE)


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(text)]


def parse_ts(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value)


def phrase_in_message(message: str, phrase: str) -> bool:
    return phrase.lower() in (message or "").lower()
