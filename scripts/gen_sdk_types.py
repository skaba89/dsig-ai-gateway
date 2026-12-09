#!/usr/bin/env python3
"""Génère les types des SDK (Python et TypeScript) depuis docs/openapi.json.

Source unique du contrat : la CI régénère et exige `git diff --exit-code`,
donc un changement d'API non répercuté dans les SDK fait échouer la CI.

    python scripts/gen_sdk_types.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "docs" / "openapi.json"
PY_OUT = ROOT / "sdk" / "python" / "dsig_gateway" / "types.py"
TS_OUT = ROOT / "sdk" / "typescript" / "src" / "types.ts"
HEADER = "Généré par scripts/gen_sdk_types.py depuis docs/openapi.json — ne pas modifier."
# Schémas internes à FastAPI (formulaires multipart, erreurs de validation).
SKIP = ("Body_", "HTTPValidationError", "ValidationError")


def ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def py_type(s: dict) -> str:
    if "$ref" in s:
        return ref_name(s["$ref"])
    if "anyOf" in s:
        parts = [py_type(x) for x in s["anyOf"]]
        return " | ".join(dict.fromkeys(parts))
    t = s.get("type")
    if t == "array":
        return f"list[{py_type(s.get('items', {}))}]"
    if t == "object":
        return "dict[str, Any]"
    scalars = {"string": "str", "integer": "int", "number": "float", "boolean": "bool", "null": "None"}
    return scalars.get(t, "Any")


def ts_type(s: dict) -> str:
    if "$ref" in s:
        return ref_name(s["$ref"])
    if "anyOf" in s:
        return " | ".join(dict.fromkeys(ts_type(x) for x in s["anyOf"]))
    t = s.get("type")
    if t == "array":
        inner = ts_type(s.get("items", {}))
        return f"{inner}[]" if inner.isidentifier() else f"Array<{inner}>"
    if t == "object":
        return "Record<string, unknown>"
    return {"string": "string", "integer": "number", "number": "number", "boolean": "boolean",
            "null": "null"}.get(t, "unknown")


def schemas() -> list[tuple[str, dict]]:
    comps = json.loads(SPEC.read_text("utf-8"))["components"]["schemas"]
    return [(n, s) for n, s in sorted(comps.items()) if not n.startswith(SKIP)]


def gen_python() -> str:
    blocks = []
    for name, s in schemas():
        if "enum" in s:
            blocks.append(f"{name} = Literal[{', '.join(json.dumps(v) for v in s['enum'])}]")
            continue
        req = set(s.get("required", []))
        lines = [f"class {name}(TypedDict):"]
        for p, ps in s.get("properties", {}).items():
            t = py_type(ps)
            lines.append(f"    {p}: {t}" if p in req else f"    {p}: NotRequired[{t}]")
        if len(lines) == 1:
            lines.append("    pass")
        blocks.append("\n".join(lines))
    head = (f'"""{HEADER}"""\n# ruff: noqa: E501\nfrom __future__ import annotations\n\n'
            "from typing import Any, Literal, NotRequired, TypedDict\n")
    # Classes d'abord, alias Literal ensuite (annotations différées : l'ordre est libre).
    blocks.sort(key=lambda b: not b.startswith("class "))
    return head + "".join(f"\n\n{b}\n" for b in blocks)


def gen_ts() -> str:
    out = [f"// {HEADER}", ""]
    for name, s in schemas():
        if "enum" in s:
            out.append(f"export type {name} = {' | '.join(json.dumps(v) for v in s['enum'])};")
            out.append("")
            continue
        req = set(s.get("required", []))
        out.append(f"export interface {name} {{")
        for p, ps in s.get("properties", {}).items():
            out.append(f"  {p}{'' if p in req else '?'}: {ts_type(ps)};")
        out.append("}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def main() -> None:
    PY_OUT.write_text(gen_python(), "utf-8", newline="\n")
    TS_OUT.parent.mkdir(parents=True, exist_ok=True)
    TS_OUT.write_text(gen_ts(), "utf-8", newline="\n")
    print(PY_OUT.relative_to(ROOT), TS_OUT.relative_to(ROOT))


if __name__ == "__main__":
    main()
