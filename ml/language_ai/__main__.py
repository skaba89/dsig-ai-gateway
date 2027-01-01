"""Inventaire lisible : ``python -m language_ai`` depuis ``ml/``. Lecture seule, sans reseau."""
from __future__ import annotations

import json
import sys

from .registry import Registry, Stage


def main() -> int:
    registry = Registry.load()
    for model in registry:
        locales = model.locales or ("-",)
        for locale in locales:
            reasons = registry.reasons(model.model_id, Stage.ACQUIRE, locale)
            print(json.dumps({"model": model.model_id, "task": model.task, "locale": locale,
                              "status": model.status.value, "acquire": not reasons, "reasons": reasons},
                             ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
