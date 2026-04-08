#!/usr/bin/env python3

from __future__ import annotations

import json
import re
from pathlib import Path


SOURCE = Path("/Users/kurtiswallis/Downloads/bet99 articles.json")
TARGET = Path("/Users/kurtiswallis/Documents/New project/bethaven articles.json")


REPLACEMENTS = [
    (re.compile(r"staxxonline", re.IGNORECASE), "BetHaven"),
    (re.compile(r"staxx", re.IGNORECASE), "BetHaven"),
]


def transform_text(value: str) -> str:
    result = value
    for pattern, replacement in REPLACEMENTS:
        result = pattern.sub(replacement, result)
    return result


def normalize_custom_url(value: str) -> str:
    value = transform_text(value)
    value = value.lower()
    value = re.sub(r"[^a-z0-9-]+", "-", value)
    value = re.sub(r"-{2,}", "-", value).strip("-")
    return value


def main() -> int:
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    changed_counts = {
        "title": 0,
        "body": 0,
        "customUrl": 0,
        "accessUrl": 0,
    }

    for article in data.get("articles", []):
        for field in changed_counts:
            value = article.get(field)
            if isinstance(value, str):
                if field == "customUrl":
                    new_value = normalize_custom_url(value)
                else:
                    new_value = transform_text(value)
                if new_value != value:
                    article[field] = new_value
                    changed_counts[field] += 1

    TARGET.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(TARGET), "changed": changed_counts}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
