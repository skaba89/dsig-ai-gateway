"""Measure reference lookup on the actual working tree. Requires engine."""
import json
import statistics
import time

import engine

CASES = {
    "OllamaClient": "app/gateway/llm.py",
    "QuotaExceeded": "app/gateway/quota.py",
    "HybridConfig": "app/gateway/rag/__init__.py",
}


def baseline(query):
    files = sorted(n for n in engine.run("git", "ls-files", "-z").split("\0") if engine.eligible(n))
    return "".join(
        engine.run("rg", "--no-config", "--no-heading", "--color=never", "-HnF", "--sort", "path",
                   "--", query, *files[i:i+32], allowed=(0, 1))
        for i in range(0, len(files), 32)
    )


def measure():
    rows = []
    for query, file in CASES.items():
        samples = {"raw": [], "selected": []}
        for iteration in range(6):
            order = list(samples)[::1 if iteration % 2 == 0 else -1]
            for mode in order:
                start = time.perf_counter()
                output = baseline(query) if mode == "raw" else engine.context(query, 1200)
                samples[mode].append(1000 * (time.perf_counter() - start))
                if not any(line.startswith(file + ":") and "class " + query in line
                           for line in output.splitlines()):
                    raise ValueError(f"{query}: définition manquante")
                if iteration == 5:
                    rows.append(dict(query=query, mode=mode, size_bytes=len(output.encode()),
                                     median_ms=round(statistics.median(samples[mode]), 2), found=True))
    return dict(head=engine.run("git", "rev-parse", "HEAD").strip(), runs=6, budget_bytes=1200,
                tokens=None, cost=None, results=rows)


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
