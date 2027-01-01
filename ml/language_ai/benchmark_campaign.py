"""P06: inventory of actual offline benchmark prerequisites; never downloads weights."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import bench
from .registry import GateRefused, Registry, RegistryError, Stage, verify_artifacts

NATIONAL_LOCALES = ("sus-Latn", "fuf-Latn", "emk-Latn", "kqs-Latn", "gkp-Latn", "tod-Latn")
TASKS = ("translate", "tts", "asr")


def prerequisite(registry: Registry, model_id: str, locale: str, weights: Path) -> dict:
    """No filesystem access before licensing; a READY result is not evidence of inference."""
    row = {"model": model_id, "locale": locale, "verdict": "NOT_RUN"}
    try:
        model = registry.require(model_id, Stage.RUN, locale)
    except GateRefused as exc:
        return {**row, "status": "BLOCKED_LICENSE", "reasons": exc.reasons}
    except RegistryError:
        return {**row, "status": "BLOCKED_REGISTRY", "reasons": ["unknown_or_invalid_model"]}
    try:
        # A model-specific directory contains only locally supplied pinned artifacts.
        root = weights / model.model_id
        if weights.is_symlink() or root.is_symlink():
            raise RegistryError("unsafe_or_missing_file")
        verify_artifacts(model, root)
    except (OSError, RegistryError) as exc:
        return {**row, "status": "BLOCKED_ARTIFACT", "reasons": [
            str(exc) if isinstance(exc, RegistryError) else "missing_or_unreadable_artifact"]}
    return {**row, "status": "READY_FOR_ADAPTER", "revision": model.revision,
            "task": model.task, "reasons": ["inference_not_executed"]}


def inventory(registry: Registry, weights: Path) -> dict:
    """One row per exact locale and task, even if no candidate exists."""
    rows = []
    for locale in NATIONAL_LOCALES:
        for task in TASKS:
            candidates = [m for m in registry if m.task == task and locale in m.locales]
            rows.append({"locale": locale, "task": task, "verdict": "NOT_RUN",
                         "candidates": [prerequisite(registry, m.model_id, locale, weights)
                                        for m in candidates],
                         "status": "CANDIDATES_REVIEWED" if candidates else "NO_EXACT_CANDIDATE"})
    return {"schema_version": 1, "scope": "offline_benchmark_only",
            "models_executed": 0, "languages_qualified": 0, "rows": rows}


def run_translation(registry: Registry, model_id: str, locale: str, weights: Path,
                    engine: bench.Engine, corpus: Path, output: Path, *,
                    memory_mib: int, disk_mib: int, repeats: int = 3,
                    timeout_s: float = 60, budget_s: float = 1800) -> dict:
    """Internal integration point for a trusted, locally installed translation adapter.

    Caller supplies adapter code (not a command string); it must enforce per-call
    timeout and offline execution. A readiness check or fixture must never be
    treated as a measured model. Does not certify the adapter implementation.
    """
    readiness = prerequisite(registry, model_id, locale, weights)
    if readiness["status"] != "READY_FOR_ADAPTER":
        return readiness
    model = registry.get(model_id)
    if model.task != "translate" or (engine.name, engine.revision, engine.evidence) != (
            model_id, model.revision, "model"):
        return {**readiness, "status": "BLOCKED_ADAPTER", "reasons": ["adapter_identity_or_task"]}
    if (type(repeats) is not int or repeats < 1 or timeout_s <= 0 or budget_s <= 0
            or type(memory_mib) is not int or memory_mib < 1 or type(disk_mib) is not int or disk_mib < 1):
        raise ValueError("invalid_resources_or_limits")
    # New output only: never treat a pre-existing user-supplied log as model evidence.
    if output.exists() or output.is_symlink():
        raise ValueError("output_exists")
    reasons = bench.preflight(output, memory_mib, disk_mib)
    if reasons:
        return {**readiness, "status": "BLOCKED_RESOURCE", "reasons": reasons}
    cases, sha = bench.load_corpus(corpus)
    state = bench.run(engine, cases, sha, locale, output, repeats=repeats, timeout_s=timeout_s,
                      budget_s=budget_s)
    if state != "complete":
        return {**readiness, "status": state, "reasons": ["incomplete"]}
    result = bench.report(output, len(cases) * repeats)
    # Even a technical pass is not language approval; label provenance.
    return {**result, "status": "MEASURED_BY_ADAPTER", "revision": model.revision,
            "adapter_provenance": "caller_attested", "languages_qualified": 0}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path, required=True,
                        help="Local directory containing model-id subdirectories; never created.")
    args = parser.parse_args(argv)
    print(json.dumps(inventory(Registry.load(), args.weights), ensure_ascii=False, indent=2))
    return 3  # Inventory never runs a model or qualifies a language.


if __name__ == "__main__":
    raise SystemExit(main())
