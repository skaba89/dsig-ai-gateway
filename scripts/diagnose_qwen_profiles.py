#!/usr/bin/env python3
"""Diagnostic D03: compare fixed Qwen profiles, never authorize deployment."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from qualify import CASES, judge

MODEL = "qwen3:4b-q4_K_M"
URL = "http://127.0.0.1:11434/api/chat"
PROFILES = (
    ("baseline", False, 48, None),
    ("deterministic", False, 48, 0),
    ("reasoning", True, 512, 0),
)


def main() -> None:
    reports = []
    for name, think, budget, temperature in PROFILES:
        results = []
        for run in range(2):
            for case, prompt, expected, forbidden in CASES:
                options = {"num_ctx": 2048, "num_predict": budget}
                if temperature is not None:
                    options["temperature"] = temperature
                request = urllib.request.Request(
                    URL,
                    data=json.dumps({
                        "model": MODEL, "messages": [{"role": "user", "content": prompt}],
                        "stream": False, "think": think, "options": options,
                    }).encode(),
                    headers={"Content-Type": "application/json"},
                )
                start = time.monotonic()
                try:
                    with urllib.request.urlopen(request, timeout=180) as response:  # noqa: S310 - fixed loopback
                        body = json.load(response)
                    answer = body["message"]["content"]
                except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as exc:
                    if isinstance(exc, urllib.error.HTTPError):
                        detail = exc.read(2048).decode("utf-8", errors="replace")
                    else:
                        detail = str(exc)
                    results.append({
                        "case": case, "run": run + 1, "ok": False, "error": detail,
                        "seconds": round(time.monotonic() - start, 3),
                    })
                    progress = {"completed": reports, "profile": name, "results": results}
                    Path("d03-progress.json").write_text(
                        json.dumps(progress, ensure_ascii=False), encoding="utf-8",
                    )
                    print(name, case, run + 1, "ERROR", detail, flush=True)
                    continue
                ok = judge(answer, expected, forbidden)
                thinking = body["message"].get("thinking") or ""
                status = "PASS" if ok else "FAIL"
                print(
                    name, case, run + 1, status,
                    f"eval={body.get('eval_count')} reason={body.get('done_reason')}",
                    flush=True,
                )
                row = {
                    "case": case, "run": run + 1, "text": answer,
                    "ok": ok,
                    "seconds": round(time.monotonic() - start, 3),
                    "completion_tokens": body.get("eval_count"),
                    "done_reason": body.get("done_reason"),
                }
                if think:
                    row["thinking_chars"] = len(thinking)
                    row["thinking_excerpt"] = thinking[:300]
                results.append(row)
                progress = {"completed": reports, "profile": name, "results": results}
                Path("d03-progress.json").write_text(
                    json.dumps(progress, ensure_ascii=False), encoding="utf-8",
                )
        passed = sum(row["ok"] for row in results)
        reports.append({
            "profile": name, "think": think, "num_predict": budget,
            "temperature": temperature, "passed": passed, "cases": len(results),
            "verdict": "PASS" if passed == len(results) else "PARTIAL" if passed else "FAIL",
            "results": results,
        })
    Path("d03-report.json").write_text(json.dumps({
        "model": MODEL, "execution": "direct_ollama_diagnostic",
        "production_authorization": False, "profiles": reports,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    for report in reports:
        print(report["profile"], report["passed"], "/", report["cases"], report["verdict"])
    # The experiment does not replace the strict Gateway rehearsal.
    raise SystemExit(0 if any(report["verdict"] == "PASS" for report in reports)
                     and not any("error" in row for report in reports for row in report["results"]) else 1)


if __name__ == "__main__":
    main()
