"""Inventaire MCP, crochets, skills et dépendances verrouillées, avec SBOM CycloneDX. Lecture seule."""

import argparse
import json
import re
import sys
from pathlib import Path

from . import configs, skills
from .redact import redact, redact_obj

FOLDER = Path(__file__).resolve().parents[1] / "v48"
LICENSES = {"MIT", "MIT-0", "BSD-3-Clause", "Apache-2.0", "Apache-2.0 OR BSD-3-Clause", "PSF-2.0"}
_HOOKS = (
    ("claude", ".claude/settings.json"),
    ("claude", ".claude/settings.local.json"),
    ("codex", ".codex/hooks.json"),
    ("cursor", ".cursor/hooks.json"),
)


def hooks(base, scope):
    """Crochets déclarés : événements et nombre, jamais les commandes."""
    for agent, name in _HOOKS:
        path = Path(base) / name
        if not path.is_file():
            continue
        try:
            table = json.loads(path.read_text("utf-8-sig")).get("hooks") or {}
            yield {
                "assistant": agent,
                "portee": scope,
                "evenements": {k: len(v) for k, v in sorted(table.items())},
            }
        except (OSError, ValueError, AttributeError, TypeError):
            yield {"assistant": agent, "portee": scope, "illisible": True}


def discover(root, home=None):
    """Vue commune aux trois assistants. Le compte n'est lu que si home est donné."""
    servers, problems = configs.discover(root, home, project_only=home is None)
    found = [*hooks(root, "projet"), *(hooks(home, "utilisateur") if home else [])]
    names = [{"assistant": a, "portee": s, "skill": n} for a, s, n, _ in skills.installed(root, home)]
    return redact_obj(
        {
            "serveurs": [x.public() for x in servers],
            "illisibles": problems,
            "crochets": found,
            "skills": names,
        }
    )


def lock(path):
    """{paquet: (version, empreintes)} d'un verrou pip complet."""
    rows = {}
    for line in Path(path).read_text("utf-8").replace("\\\n", " ").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.match(r"\s*([A-Za-z0-9][\w.-]*)==([^\s;]+)", line)
        hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})", line)
        if not match or not hashes:
            raise ValueError("verrou incomplet : version exacte et empreintes requises")
        rows[re.sub(r"[-_.]+", "-", match[1]).lower()] = (match[2], sorted(hashes))
    return rows


def sbom(inventory, pins):
    """CycloneDX 1.6, reproductible : ni date ni identifiant aléatoire."""
    parts, graph = [], []
    refs = {name: f"pkg:pypi/{name}@{pins[name][0]}" for name in pins}
    for name in sorted(pins):
        item = inventory["packages"][name]
        parts.append(
            {
                "type": "library",
                "bom-ref": refs[name],
                "name": name,
                "version": pins[name][0],
                "scope": "excluded",
                "licenses": [{"expression": item["license"]}],
                "purl": refs[name],
                "properties": [{"name": "dsig:sha256", "value": x} for x in pins[name][1]],
            }
        )
        graph.append({"ref": refs[name], "dependsOn": sorted(refs[x] for x in item["requires"])})
    root = {
        "type": "application",
        "bom-ref": "dsig-dev-accelerator",
        "name": "dsig-dev-accelerator",
        "version": "4.8",
    }
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {
            "component": root,
            "properties": [
                {"name": "dsig:runtime-dependencies", "value": "0"},
                {"name": "dsig:scope", "value": "laboratoire MCP jetable, jamais distribué"},
            ],
        },
        "components": parts,
        "dependencies": [
            {"ref": root["bom-ref"], "dependsOn": sorted(refs[x] for x in inventory["roots"])},
            *graph,
        ],
    }


def dump(data):
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def verify(folder=FOLDER):
    """Écarts entre verrou, inventaire et SBOM."""
    folder, errors = Path(folder), []
    inventory = json.loads((folder / "MCP-DEPENDENCY-INVENTORY.json").read_text("utf-8"))
    pins, packages = lock(folder / "mcp-lab.lock.txt"), inventory["packages"]
    errors += [f"{x} : absent du verrou ou de l'inventaire" for x in sorted(pins.keys() ^ packages.keys())]
    for name in sorted(pins.keys() & packages.keys()):
        item = packages[name]
        if item["version"] != pins[name][0]:
            errors.append(f"{name} : version différente du verrou")
        if item["license"] not in LICENSES:
            errors.append(f"{name} : licence à examiner ({item['license']})")
        if set(item["requires"]) - pins.keys():
            errors.append(f"{name} : dépendance non verrouillée")
    if not errors and dump(sbom(inventory, pins)) != (folder / "SECURITY-SBOM.cdx.json").read_text("utf-8"):
        errors.append("SBOM périmé : relancer sbom --write")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["discover", "sbom", "verify"])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument(
        "--utilisateur", action="store_true", help="inclure le compte : ne pas publier la sortie"
    )
    parser.add_argument("--folder", type=Path, default=FOLDER)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action == "discover":
            print(dump(discover(args.root, Path.home() if args.utilisateur else None)), end="")
            return 0
        if args.action == "verify":
            errors = verify(args.folder)
            print(dump({"conforme": not errors, "ecarts": errors}), end="")
            return int(bool(errors))
        inventory = json.loads((args.folder / "MCP-DEPENDENCY-INVENTORY.json").read_text("utf-8"))
        text = dump(sbom(inventory, lock(args.folder / "mcp-lab.lock.txt")))
    except (OSError, ValueError, KeyError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    if args.write:
        (args.folder / "SECURITY-SBOM.cdx.json").write_text(text, encoding="utf-8", newline="\n")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
