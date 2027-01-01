"""Avertit, sans jamais bloquer, quand une PR casse le contrat OpenAPI des applications clientes.

Appelé par la CI : python scripts/openapi_breaking_warning.py HEAD^1
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOWN = 9  # GitHub affiche au plus dix annotations par étape


def warning(text: str) -> str:
    """Annotation GitHub. Un nom de champ vient de la PR : il ne doit pas former une autre commande."""
    return "::warning::" + text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def cell(text: str) -> str:
    return " ".join(text.replace("|", "\\|").replace("`", "'").replace("<", "&lt;").split())


def render(code: int, output: str) -> tuple[list[str], str]:
    """(annotations, résumé Markdown). Un contrôle impossible se voit aussi."""
    try:
        report = json.loads(output) if code in (0, 1) else None
        rows = report["constats"]
    except (ValueError, KeyError, TypeError):
        text = "Ruptures OpenAPI : contrôle impossible, à faire à la main."
        return [warning(text)], f"### Contrat OpenAPI\n\n{text}\n"
    broken = [x for x in rows if x["gravite"] == "rupture"]
    lines = [warning(f"Rupture possible du contrat : {x['ou']} : {x['motif']}") for x in broken[:SHOWN]]
    if len(broken) > SHOWN:
        lines.append(warning(f"{len(broken) - SHOWN} autres ruptures, voir le résumé de l'exécution."))
    if not rows:
        return lines, "### Contrat OpenAPI\n\nAucune rupture ni changement à vérifier.\n"
    counts = f"{len(broken)} rupture(s), {len(rows) - len(broken)} point(s) à vérifier"
    summary = f"### Contrat OpenAPI : {counts}\n\n"
    summary += "Simple avertissement : prévenir les applications clientes avant de fusionner.\n\n"
    summary += "| Gravité | Où | Motif |\n|---|---|---|\n"
    summary += "".join(f"| {x['gravite']} | {cell(x['ou'])} | {cell(x['motif'])} |\n" for x in rows[:200])
    return lines, summary


def main(base: str) -> int:
    command = [sys.executable, "-B", str(ROOT / "dev-accelerator" / "dsig.py"), "api", "breaking"]
    command += ["--root", str(ROOT), f"--base={base}"]
    try:
        done = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=60)  # noqa: S603
        code, output = done.returncode, done.stdout
    except (OSError, subprocess.SubprocessError):
        code, output = 2, ""
    lines, summary = render(code, output)
    print("\n".join(lines) or "Contrat OpenAPI : aucune rupture.")
    if target := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(target, "a", encoding="utf-8") as file:
            file.write(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "HEAD^1"))
