"""A01 — registre des schémas admis et validation stricte des sorties structurées.

Le registre opérateur (fichier JSON, `AI_STRUCTURED_REGISTRY`) ne contient que des
empreintes : la source des schémas et des consignes reste l'application cliente, mais
toute modification exige une nouvelle entrée validée par l'opérateur. Sans registre,
aucun schéma n'est admis.

Le validateur couvre volontairement un sous-ensemble de JSON Schema (types simples,
objets fermés, tableaux, énumérations, bornes, `anyOf`, `$ref` locaux, format `date`) :
un schéma hors de ce sous-ensemble est refusé plutôt qu'à moitié vérifié.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..contracts.common import SLUG
from ..contracts.structured import SCHEMA_ID

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TYPES = {"string", "integer", "number", "boolean", "null", "object", "array"}
_KEYWORDS = {
    "type", "properties", "required", "additionalProperties", "items", "enum", "const",
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength",
    "minItems", "maxItems", "anyOf", "$ref", "title", "description", "default", "format",
}
MAX_DEPTH = 10
MAX_NODES = 400


class StructuredRefused(Exception):
    """Refus avec un code stable, sans contenu client."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def fingerprint_schema(schema: dict[str, Any]) -> str:
    canonical = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# Phrase fixe qui précède le schéma dans le message système : la contrainte de
# grammaire d'Ollama (`format`) impose la forme du JSON mais ne montre au modèle
# ni le rôle des champs ni leurs descriptions. Mesure du 21-12 (qwen3:8b, une
# facture fictive) : sans le schéma, montants à null, type de pièce faux, date
# au mauvais format ; avec le schéma, tout est juste.
SCHEMA_PREAMBLE = (
    "Réponds par un seul objet JSON conforme à ce schéma JSON ; "
    "la description de chaque champ indique ce qu'il doit contenir :"
)


def system_prompt(instructions: str, schema: dict[str, Any]) -> str:
    """Consigne enregistrée, puis le schéma canonique admis (mêmes octets que l'empreinte)."""
    canonical = json.dumps(schema, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"{instructions}\n\n{SCHEMA_PREAMBLE}\n{canonical}"


def fingerprint_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SchemaEntry:
    id: str
    version: int
    tenants: frozenset[str]
    schema_sha256: str
    instructions_sha256: str
    max_tokens: int


class Registry:
    def __init__(self, entries: list[SchemaEntry]) -> None:
        self._entries: dict[tuple[str, int], SchemaEntry] = {}
        for e in entries:
            key = (e.id, e.version)
            if key in self._entries:
                raise ValueError(f"duplicate structured schema {e.id} v{e.version}")
            self._entries[key] = e

    def __len__(self) -> int:
        return len(self._entries)

    def admit(self, tenant: str, schema_id: str, version: int, schema: dict[str, Any],
              instructions: str) -> SchemaEntry:
        entry = self._entries.get((schema_id, version))
        # Inconnu ou réservé à un autre tenant : même réponse, rien n'est révélé.
        if entry is None or tenant not in entry.tenants:
            raise StructuredRefused("schema_not_allowed")
        if fingerprint_schema(schema) != entry.schema_sha256:
            raise StructuredRefused("schema_mismatch")
        if fingerprint_text(instructions) != entry.instructions_sha256:
            raise StructuredRefused("instructions_mismatch")
        check_schema(schema)
        return entry


def load_registry(path: Path | None) -> Registry:
    if path is None:
        return Registry([])
    raw = json.loads(path.read_text("utf-8"))
    if not isinstance(raw, dict) or raw.get("version") != 1 or not isinstance(raw.get("schemas"), list):
        raise ValueError("invalid structured registry")
    entries = []
    for item in raw["schemas"]:
        if not isinstance(item, dict) or set(item) != {
            "id", "version", "tenants", "schema_sha256", "instructions_sha256", "max_tokens",
        }:
            raise ValueError("invalid structured registry entry")
        if not (isinstance(item["id"], str) and re.match(SCHEMA_ID, item["id"])):
            raise ValueError("invalid structured schema id")
        if type(item["version"]) is not int or not 1 <= item["version"] <= 10_000:
            raise ValueError("invalid structured schema version")
        tenants = item["tenants"]
        if (not isinstance(tenants, list) or not tenants
                or not all(isinstance(t, str) and re.match(SLUG, t) for t in tenants)):
            raise ValueError("invalid structured schema tenants")
        for key in ("schema_sha256", "instructions_sha256"):
            if not (isinstance(item[key], str) and _HEX64.match(item[key])):
                raise ValueError(f"invalid {key}")
        if type(item["max_tokens"]) is not int or not 1 <= item["max_tokens"] <= 2_048:
            raise ValueError("invalid structured max_tokens")
        entries.append(SchemaEntry(item["id"], item["version"], frozenset(tenants),
                                   item["schema_sha256"], item["instructions_sha256"],
                                   item["max_tokens"]))
    return Registry(entries)


# --- schéma admis ----------------------------------------------------------------

def check_schema(schema: dict[str, Any]) -> None:
    """Refuse tout schéma hors du sous-ensemble vérifiable (`schema_unsupported`)."""
    if not isinstance(schema, dict):
        raise StructuredRefused("schema_unsupported")
    defs = schema.get("$defs", {})
    if not isinstance(defs, dict):
        raise StructuredRefused("schema_unsupported")
    root = {k: v for k, v in schema.items() if k != "$defs"}
    if root.get("type") != "object":
        raise StructuredRefused("schema_unsupported")
    count = [0]
    _check_node(root, defs, 0, count)
    for node in defs.values():
        _check_node(node, defs, 1, count)


def _check_node(node: Any, defs: dict[str, Any], depth: int, count: list[int]) -> None:
    count[0] += 1
    if depth > MAX_DEPTH or count[0] > MAX_NODES or not isinstance(node, dict):
        raise StructuredRefused("schema_unsupported")
    if set(node) - _KEYWORDS:
        raise StructuredRefused("schema_unsupported")
    if "$ref" in node:
        ref = node["$ref"]
        if (set(node) - {"$ref", "title", "description", "default"} or not isinstance(ref, str)
                or not ref.startswith("#/$defs/") or ref[len("#/$defs/"):] not in defs):
            raise StructuredRefused("schema_unsupported")
        return
    if "anyOf" in node:
        options = node["anyOf"]
        if not isinstance(options, list) or not 1 <= len(options) <= 8:
            raise StructuredRefused("schema_unsupported")
        for option in options:
            _check_node(option, defs, depth + 1, count)
        return
    types = _types(node)
    if node.get("format") not in (None, "date") or ("format" in node and types != {"string"}):
        raise StructuredRefused("schema_unsupported")
    if "object" in types:
        props = node.get("properties", {})
        required = node.get("required", [])
        if (types != {"object"} or not isinstance(props, dict)
                or node.get("additionalProperties") is not False
                or not isinstance(required, list) or not set(required) <= set(props)):
            raise StructuredRefused("schema_unsupported")
        for child in props.values():
            _check_node(child, defs, depth + 1, count)
    elif "additionalProperties" in node or "properties" in node or "required" in node:
        raise StructuredRefused("schema_unsupported")
    if "array" in types:
        if types != {"array"} or "items" not in node:
            raise StructuredRefused("schema_unsupported")
        _check_node(node["items"], defs, depth + 1, count)
    elif "items" in node:
        raise StructuredRefused("schema_unsupported")
    if "enum" in node and (not isinstance(node["enum"], list) or not 1 <= len(node["enum"]) <= 500):
        raise StructuredRefused("schema_unsupported")
    for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        if key in node and (type(node[key]) not in (int, float) or not math.isfinite(node[key])):
            raise StructuredRefused("schema_unsupported")
    for key in ("minLength", "maxLength", "minItems", "maxItems"):
        if key in node and (type(node[key]) is not int or node[key] < 0):
            raise StructuredRefused("schema_unsupported")


def _types(node: dict[str, Any]) -> set[str]:
    t = node.get("type")
    if t is None:
        if "enum" in node or "const" in node:
            return set()
        raise StructuredRefused("schema_unsupported")
    types = {t} if isinstance(t, str) else set(t) if isinstance(t, list) else None
    if not types or not types <= _TYPES or (isinstance(t, list) and len(t) != len(types)):
        raise StructuredRefused("schema_unsupported")
    return types


# --- sortie du modèle ------------------------------------------------------------

def _reject_constant(_: str) -> Any:
    raise ValueError("non-finite number")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def parse_output(text: str, schema: dict[str, Any]) -> dict[str, Any]:
    """Objet JSON strictement conforme, ou `output_invalid`. Aucune réparation."""
    try:
        value = json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicates)
    except (ValueError, RecursionError):
        raise StructuredRefused("output_invalid") from None
    if not isinstance(value, dict):
        raise StructuredRefused("output_invalid")
    defs = schema.get("$defs", {})
    if not _valid(value, {k: v for k, v in schema.items() if k != "$defs"}, defs):
        raise StructuredRefused("output_invalid")
    return value


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return a == b
    return type(a) is type(b) and a == b


def _is(value: Any, t: str) -> bool:
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return type(value) is int
    if t == "number":
        return type(value) in (int, float) and math.isfinite(value)
    if t == "boolean":
        return type(value) is bool
    if t == "null":
        return value is None
    if t == "object":
        return isinstance(value, dict)
    return isinstance(value, list)


def _valid(value: Any, node: dict[str, Any], defs: dict[str, Any]) -> bool:
    if "$ref" in node:
        return _valid(value, defs[node["$ref"][len("#/$defs/"):]], defs)
    if "anyOf" in node:
        return any(_valid(value, option, defs) for option in node["anyOf"])
    if "enum" in node and not any(_same(value, e) for e in node["enum"]):
        return False
    if "const" in node and not _same(value, node["const"]):
        return False
    types = node.get("type")
    if types is not None:
        wanted = [types] if isinstance(types, str) else types
        if not any(_is(value, t) for t in wanted):
            return False
    if isinstance(value, str):
        if len(value) < node.get("minLength", 0) or len(value) > node.get("maxLength", math.inf):
            return False
        if node.get("format") == "date":
            if not _DATE.match(value):
                return False
            try:
                dt.date.fromisoformat(value)
            except ValueError:
                return False
    elif type(value) in (int, float):
        if ("minimum" in node and value < node["minimum"]) or (
                "maximum" in node and value > node["maximum"]):
            return False
        if ("exclusiveMinimum" in node and value <= node["exclusiveMinimum"]) or (
                "exclusiveMaximum" in node and value >= node["exclusiveMaximum"]):
            return False
    elif isinstance(value, list):
        if len(value) < node.get("minItems", 0) or len(value) > node.get("maxItems", math.inf):
            return False
        if "items" in node and not all(_valid(v, node["items"], defs) for v in value):
            return False
    elif isinstance(value, dict):
        props = node.get("properties", {})
        if not set(node.get("required", [])) <= set(value) or not set(value) <= set(props):
            return False
        if not all(_valid(v, props[k], defs) for k, v in value.items()):
            return False
    return True
