"""Ruptures de compatibilité entre deux versions d'un contrat OpenAPI 3.1. Lecture seule, aucun appel à l'API.

Une requête rompt si la nouvelle version accepte moins ; une réponse, si elle peut rendre autre chose.
Ce qui ne se décide pas sans connaître les clients est « a_verifier », jamais passé sous silence.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

BREAK, REVIEW = "rupture", "a_verifier"
CONTRACT = "docs/openapi.json"
_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
# Sans effet sur ce qui est accepté ou rendu.
_PROSE = {"title", "description", "examples", "example", "summary", "deprecated", "$comment", "externalDocs"}
_LOWER = {"minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties"}
_UPPER = {"maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties"}
_LISTS = ("allOf", "prefixItems")  # comparés élément par élément
_HANDLED = (
    {"type", "enum", "const", "anyOf", "oneOf", "properties", "required", "additionalProperties", "items"}
    | {"default", "$ref"}
    | _LOWER
    | _UPPER
    | _PROSE
)


class Comparison:
    def __init__(self, old, new):
        self.old, self.new, self.found, self._seen = old, new, [], set()

    def add(self, level, where, reason):
        row = {"gravite": level, "ou": where, "motif": reason}
        if row not in self.found:
            self.found.append(row)

    @staticmethod
    def _resolve(document, item):
        """Suit les références locales. Une référence externe ou en boucle est une erreur, pas un silence."""
        for _ in range(20):
            if not isinstance(item, dict) or "$ref" not in item:
                return item
            path = item["$ref"]
            if not isinstance(path, str) or not path.startswith("#/"):
                raise ValueError("référence externe non analysée")
            target = document
            for part in path[2:].split("/"):
                target = target[part.replace("~1", "/").replace("~0", "~")]
            rest = {k: v for k, v in item.items() if k != "$ref" and k not in _PROSE}
            item = {**target, **rest} if rest else target
        raise ValueError("références en boucle")

    def _variants(self, document, schema):
        """Formes possibles d'un schéma : anyOf, oneOf et listes de types mis à plat."""
        schema = self._resolve(document, schema)
        if schema is True or schema is False:
            return [] if schema is False else [{}]
        for word in ("anyOf", "oneOf"):
            if word in schema:
                common = {k: v for k, v in schema.items() if k != word and k not in _PROSE}
                return _merged(
                    {**y, **common} if common else y
                    for x in schema[word]
                    for y in self._variants(document, x)
                )
        if isinstance(schema.get("type"), list):
            return [{**schema, "type": x} for x in schema["type"]]
        if "const" in schema:
            schema = {k: v for k, v in schema.items() if k != "const"} | {"enum": [schema["const"]]}
        return [schema]

    def schema(self, old, new, where, request):
        """Compare deux schémas. request : le client envoie ; sinon, il reçoit."""
        mark = (json.dumps([old, new], sort_keys=True), request)
        if mark in self._seen:  # schéma récursif
            return
        self._seen.add(mark)
        try:
            self._compare(old, new, where, request)
        finally:  # le même schéma est comparé de nouveau ailleurs, pour citer chaque opération touchée
            self._seen.discard(mark)

    def _compare(self, old, new, where, request):
        before, after = self._variants(self.old, old), self._variants(self.new, new)
        if len(before) == len(after) == 1:
            return self._single(before[0], after[0], where, request)
        # Requête : toute forme déjà envoyée doit rester acceptée. Réponse : toute forme rendue, déjà connue.
        for item in before if request else after:
            others = after if request else before
            trials = []
            for other in others:
                trial = Comparison(self.old, self.new)
                trial._seen = set(self._seen)
                trial._single(*((item, other) if request else (other, item)), where, request)
                trials.append(trial.found)
            best = min(trials, key=lambda x: (sum(y["gravite"] == BREAK for y in x), len(x)), default=None)
            same = [x for x in others if x.get("type") == item.get("type")]
            if best is None or (not same and any(x["gravite"] == BREAK for x in best)):
                label = item.get("type", "quelconque")
                text = f"forme {label} n'est plus acceptée" if request else f"forme {label} nouvelle"
                self.add(BREAK, where, text)
            else:
                for row in best:
                    self.add(row["gravite"], row["ou"], row["motif"])

    def _single(self, old, new, where, request):
        kinds = old.get("type"), new.get("type")
        source, target = kinds if request else kinds[::-1]
        # source : ce qui circule ; target : ce que le destinataire sait traiter.
        if target is not None and source != target and (source, target) != ("integer", "number"):
            return self.add(BREAK, where, f"type {kinds[0] or 'libre'} devenu {kinds[1] or 'libre'}")
        self._values(old, new, where, request)
        if "properties" in old or "properties" in new or "object" in kinds:
            self._object(old, new, where, request)
        if "items" in old or "items" in new:
            self.schema(old.get("items", True), new.get("items", True), f"{where}[]", request)
        for key in sorted((old.keys() | new.keys()) - _HANDLED):
            first, last = old.get(key), new.get(key)
            if (
                key in _LISTS
                and isinstance(first, list)
                and isinstance(last, list)
                and len(first) == len(last)
            ):
                for one, two in zip(first, last, strict=True):
                    self.schema(one, two, where, request)
            elif first != last:
                self.add(REVIEW, where, f"{key} modifié")
            elif '"$ref"' in json.dumps(first):  # texte identique, contenu référencé peut-être changé
                self.add(REVIEW, where, f"{key} non analysé")

    def _values(self, old, new, where, request):
        before, after = old.get("enum"), new.get("enum")
        if before != after:
            gone = None if before is None else [x for x in before if after is not None and x not in after]
            more = None if after is None else [x for x in after if before is not None and x not in before]
            if request and after is not None and (before is None or gone):
                self.add(BREAK, where, "valeurs acceptées réduites" + _names(gone))
            if not request and before is not None and (after is None or more):
                self.add(REVIEW, where, "valeurs rendues élargies" + _names(more))
        if not request:
            return
        for key in sorted(_LOWER | _UPPER):
            first, last = old.get(key), new.get(key)
            if last is not None and (first is None or (last > first if key in _LOWER else last < first)):
                self.add(BREAK, where, f"{key} plus strict : {first} devenu {last}")
        if old.get("default") != new.get("default"):
            self.add(REVIEW, where, "valeur par défaut modifiée")

    def _object(self, old, new, where, request):
        before, after = old.get("properties", {}), new.get("properties", {})
        must_before, must_after = set(old.get("required", [])), set(new.get("required", []))
        extra_before, extra_after = (x.get("additionalProperties", True) for x in (old, new))
        for name in sorted(before.keys() - after.keys()):
            if not request:
                self.add(BREAK, f"{where}.{name}", "champ retiré de la réponse")
            elif extra_after is False:
                self.add(BREAK, f"{where}.{name}", "champ désormais refusé")
            else:
                self.add(REVIEW, f"{where}.{name}", "champ désormais ignoré")
        if request:
            for name in sorted(must_after - must_before):
                self.add(BREAK, f"{where}.{name}", "champ devenu obligatoire")
            if extra_before is not False and extra_after is False:
                self.add(BREAK, where, "champs supplémentaires désormais refusés")
        else:
            for name in sorted((must_before - must_after) & after.keys()):
                self.add(BREAK, f"{where}.{name}", "champ qui peut désormais manquer")
        for name in sorted(before.keys() & after.keys()):
            self.schema(before[name], after[name], f"{where}.{name}", request)
        if isinstance(extra_before, dict) or isinstance(extra_after, dict):
            if extra_before is not False and extra_after is not False:
                self.schema(extra_before, extra_after, f"{where}.*", request)

    def _content(self, old, new, where, request):
        for kind in sorted(old.keys() - new.keys()):
            self.add(BREAK, where, f"format {kind} retiré")
        for kind in sorted(old.keys() & new.keys()):
            self.schema(old[kind].get("schema", True), new[kind].get("schema", True), where, request)

    def _parameters(self, document, path, item, operation):
        names = re.findall(r"\{([^}]+)\}", path)
        table = {}
        for raw in [*item.get("parameters", []), *operation.get("parameters", [])]:
            one = self._resolve(document, raw)
            # Renommer un paramètre de chemin ne change rien pour un client : seule sa position compte.
            name = names.index(one["name"]) if one["in"] == "path" else one["name"]
            table[one["in"], name.lower() if one["in"] == "header" else name] = one
        return table

    def _operation(self, where, old, new):
        before, after = self._parameters(self.old, *old), self._parameters(self.new, *new)
        for key in sorted(before.keys() | after.keys(), key=str):
            first, last, place = before.get(key), after.get(key), f"{where} {key[0]}:{key[1]}"
            if last is None:
                self.add(REVIEW, place, "paramètre retiré")
                continue
            if last.get("required") and not (first or {}).get("required"):
                self.add(BREAK, place, "paramètre devenu obligatoire")
            if first:
                self.schema(first.get("schema", True), last.get("schema", True), place, True)
        old, new = old[2], new[2]
        first, last = (
            self._resolve(x, y.get("requestBody", {})) for x, y in ((self.old, old), (self.new, new))
        )
        if last.get("required") and not first.get("required"):
            self.add(BREAK, f"{where} requête", "corps devenu obligatoire")
        self._content(first.get("content", {}), last.get("content", {}), f"{where} requête", True)
        before, after = old.get("responses", {}), new.get("responses", {})
        for code in sorted(before.keys() - after.keys()):
            level = BREAK if code.startswith("2") else REVIEW
            self.add(level, f"{where} {code}", "réponse retirée")
        for code in sorted(after.keys() - before.keys()):
            self.add(REVIEW, f"{where} {code}", "réponse nouvelle")
        for code in sorted(before.keys() & after.keys()):
            first, last = self._resolve(self.old, before[code]), self._resolve(self.new, after[code])
            self._content(first.get("content", {}), last.get("content", {}), f"{where} {code}", False)
        rules = [x.get("security", y.get("security")) for x, y in ((old, self.old), (new, self.new))]
        if rules[0] != rules[1]:
            self.add(REVIEW, where, "authentification modifiée")

    def run(self):
        tables = []
        for document in (self.old, self.new):
            table = {}
            for path, raw in document["paths"].items():
                item = self._resolve(document, raw)
                for method in _METHODS:
                    if method in item:
                        key = f"{method.upper()} {re.sub(r'{[^}]+}', '{}', path)}"
                        table[key] = (path, item, item[method])
            tables.append(table)
        before, after = tables
        for key in sorted(before.keys() - after.keys()):
            self.add(BREAK, key, "opération retirée")
        for key in sorted(before.keys() & after.keys()):
            self._operation(key, before[key], after[key])
        schemes = [x.get("components", {}).get("securitySchemes") for x in (self.old, self.new)]
        if schemes[0] != schemes[1]:
            self.add(REVIEW, "API", "moyens d'authentification modifiés")
        return sorted(self.found, key=lambda x: (x["gravite"] != BREAK, x["ou"], x["motif"]))


def _merged(variants):
    """Réunit les listes de valeurs de même type : A ou B réparti en deux formes reste A ou B."""
    kept, lists = [], {}
    for item in variants:
        if "enum" in item and not item.keys() - _PROSE - {"type", "enum", "default"}:
            kind = item.get("type")
            if kind in lists:
                lists[kind]["enum"] += [x for x in item["enum"] if x not in lists[kind]["enum"]]
                continue
            item = lists[kind] = {**item, "enum": list(item["enum"])}
        kept.append(item)
    return kept


def _names(values):
    return f" : {', '.join(map(str, values[:5]))}" if values else ""


def compare(old, new):
    """Constats triés, ruptures d'abord. Un contrat illisible lève ValueError."""
    for document in (old, new):
        if not isinstance(document, dict) or not str(document.get("openapi", "")).startswith("3."):
            raise ValueError("contrat OpenAPI 3 attendu")
    try:
        return Comparison(old, new).run()
    except (KeyError, TypeError, AttributeError, RecursionError) as error:
        raise ValueError(f"contrat mal formé : {type(error).__name__}") from None


def at_revision(root, ref, name):
    done = subprocess.run(  # noqa: S603
        [shutil.which("git"), "-C", str(root), "show", "--end-of-options", f"{ref}:{name}"],
        capture_output=True,
    )
    if done.returncode:
        raise ValueError("contrat absent de cette révision, ou révision introuvable")
    return json.loads(done.stdout)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig api breaking", description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--base", default="origin/main", help="révision que les clients utilisent")
    parser.add_argument("--revision", help="révision à contrôler ; par défaut, le fichier sur le disque")
    parser.add_argument("--fichier", default=CONTRACT)
    args = parser.parse_args(argv)
    old = at_revision(args.root, args.base, args.fichier)
    if args.revision:
        new = at_revision(args.root, args.revision, args.fichier)
    else:
        new = json.loads((args.root / args.fichier).read_text("utf-8"))
    rows = compare(old, new)
    broken = sum(x["gravite"] == BREAK for x in rows)
    report = {
        "compatible": not broken,
        "ruptures": broken,
        "a_verifier": len(rows) - broken,
        "constats": rows,
    }
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return int(bool(broken))


if __name__ == "__main__":
    sys.exit(main())
