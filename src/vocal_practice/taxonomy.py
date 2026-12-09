from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from vocal_practice.paths import TAXONOMY_PATH


@lru_cache(maxsize=1)
def load_taxonomy() -> dict[str, Any]:
    return json.loads(TAXONOMY_PATH.read_text(encoding="utf-8"))


def tag_ids() -> frozenset[str]:
    return frozenset(str(tag["id"]) for tag in load_taxonomy()["tags"])


def assert_known_tags(tags: list[str]) -> list[str]:
    known = tag_ids()
    unknown = [tag for tag in tags if tag not in known]
    if unknown:
        allowed = ", ".join(sorted(known))
        raise ValueError(f"Unknown weakness tags {unknown}. Allowed: {allowed}")
    return tags
