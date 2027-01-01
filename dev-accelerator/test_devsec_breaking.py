"""Ruptures OpenAPI : chaque règle dans les deux sens, puis le vrai contrat de la Gateway."""

import contextlib
import copy
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import dsig
from devsec.breaking import BREAK, CONTRACT, REVIEW, compare

ROOT = Path(__file__).resolve().parents[1]
TEXT, NUMBER, NULL = {"type": "string"}, {"type": "integer"}, {"type": "null"}


def body(schema):
    return {"content": {"application/json": {"schema": schema}}}


def api(request=None, response=None, schemas=None, **operation):
    item = {"responses": {"200": body(response or {})}} | operation
    if request is not None:
        item["requestBody"] = body(request)
    return {"openapi": "3.1.0", "paths": {"/x": {"post": item}}, "components": {"schemas": schemas or {}}}


def form(required=(), extra=None, **properties):
    found = {"type": "object", "properties": properties, "required": list(required)}
    return found if extra is None else found | {"additionalProperties": extra}


class Rules(unittest.TestCase):
    def levels(self, old, new):
        return [x["gravite"] for x in compare(old, new)]

    def request(self, old, new):
        return self.levels(api(old), api(new))

    def response(self, old, new):
        return self.levels(api(response=old), api(response=new))

    def test_requests(self):
        for name, old, new, expected in (
            ("identique", form(a=TEXT), form(a=TEXT), []),
            ("champ facultatif ajouté", form(a=TEXT), form(a=TEXT, b=TEXT), []),
            ("champ obligatoire ajouté", form(), form(["b"], b=TEXT), [BREAK]),
            ("champ devenu facultatif", form(["a"], a=TEXT), form(a=TEXT), []),
            ("champ ignoré", form(a=TEXT), form(), [REVIEW]),
            ("champ refusé", form(extra=False, a=TEXT), form(extra=False), [BREAK]),
            ("supplément refusé", form(), form(extra=False), [BREAK]),
            ("supplément typé", form(extra=NUMBER), form(extra=TEXT), [BREAK]),
            ("type", TEXT, NUMBER, [BREAK]),
            ("type libéré", TEXT, {}, []),
            ("type imposé", {}, TEXT, [BREAK]),
            ("entier vers nombre", NUMBER, {"type": "number"}, []),
            ("nombre vers entier", {"type": "number"}, NUMBER, [BREAK]),
            ("valeur retirée", {"enum": ["a", "b"]}, {"enum": ["a"]}, [BREAK]),
            ("valeur ajoutée", {"enum": ["a"]}, {"enum": ["a", "b"]}, []),
            ("liste imposée", TEXT, TEXT | {"enum": ["a"]}, [BREAK]),
            ("constante élargie", {"const": "a"}, {"enum": ["a", "b"]}, []),
            ("maximum abaissé", NUMBER | {"maximum": 9}, NUMBER | {"maximum": 5}, [BREAK]),
            ("maximum relevé", NUMBER | {"maximum": 5}, NUMBER | {"maximum": 9}, []),
            ("minimum imposé", TEXT, TEXT | {"minLength": 1}, [BREAK]),
            ("minimum retiré", TEXT | {"minLength": 1}, TEXT, []),
            ("motif", TEXT | {"pattern": "a"}, TEXT | {"pattern": "b"}, [REVIEW]),
            ("défaut", TEXT | {"default": "a"}, TEXT | {"default": "b"}, [REVIEW]),
            ("description", TEXT, TEXT | {"description": "x", "title": "y"}, []),
            ("éléments", {"type": "array", "items": TEXT}, {"type": "array", "items": NUMBER}, [BREAK]),
            ("nul refusé", {"anyOf": [TEXT, NULL]}, TEXT, [BREAK]),
            ("nul accepté", TEXT, {"anyOf": [TEXT, NULL]}, []),
            ("nul écrit autrement", {"anyOf": [TEXT, NULL]}, {"type": ["string", "null"]}, []),
            ("plus rien d'accepté", TEXT, False, [BREAK]),
            ("limite dans une forme", {"anyOf": [TEXT, NULL]},
             {"anyOf": [TEXT | {"maxLength": 3}, NULL]}, [BREAK]),
            ("liste répartie en deux", {"anyOf": [{"enum": ["a", "b"]}, NULL]},
             {"anyOf": [{"enum": ["a"]}, {"enum": ["b", "a"]}, NULL]}, []),
            ("commun à toutes les formes", {"anyOf": [TEXT, NULL]},
             {"anyOf": [TEXT, NULL], "default": None}, []),
            ("allOf", {"allOf": [TEXT]}, {"allOf": [NUMBER]}, [BREAK]),
            ("allOf allongé", {"allOf": [TEXT]}, {"allOf": [TEXT, TEXT]}, [REVIEW]),
        ):  # fmt: skip
            with self.subTest(name):
                self.assertEqual(self.request(old, new), expected)

    def test_responses(self):
        for name, old, new, expected in (
            ("champ ajouté", form(a=TEXT), form(a=TEXT, b=TEXT), []),
            ("champ retiré", form(a=TEXT), form(), [BREAK]),
            ("champ qui peut manquer", form(["a"], a=TEXT), form(a=TEXT), [BREAK]),
            ("champ toujours présent", form(a=TEXT), form(["a"], a=TEXT), []),
            ("type", TEXT, NUMBER, [BREAK]),
            ("nombre vers entier", {"type": "number"}, NUMBER, []),
            ("entier vers nombre", NUMBER, {"type": "number"}, [BREAK]),
            ("valeur ajoutée", {"enum": ["a"]}, {"enum": ["a", "b"]}, [REVIEW]),
            ("valeur retirée", {"enum": ["a", "b"]}, {"enum": ["a"]}, []),
            ("liste levée", TEXT | {"enum": ["a"]}, TEXT, [REVIEW]),
            ("nul possible", TEXT, {"anyOf": [TEXT, NULL]}, [BREAK]),
            ("nul écarté", {"anyOf": [TEXT, NULL]}, TEXT, []),
            ("limite plus stricte", NUMBER, NUMBER | {"maximum": 5}, []),
        ):
            with self.subTest(name):
                self.assertEqual(self.response(old, new), expected)

    def test_operations(self):
        def parameter(name="q", place="query", **more):
            return {"name": name, "in": place, "schema": TEXT} | more

        base = api(parameters=[parameter()])
        for name, new, expected in (
            ("paramètre obligatoire", api(parameters=[parameter(required=True)]), [BREAK]),
            ("nouveau obligatoire", api(parameters=[parameter(), parameter("r", required=True)]), [BREAK]),
            ("nouveau facultatif", api(parameters=[parameter(), parameter("r")]), []),
            ("paramètre retiré", api(), [REVIEW]),
            ("type du paramètre", api(parameters=[parameter(schema=NUMBER)]), [BREAK]),
            ("corps obligatoire", api(parameters=[parameter()], requestBody={"required": True}), [BREAK]),
            ("authentification", api(parameters=[parameter()], security=[{"cle": []}]), [REVIEW]),
            ("code 200 retiré", api(parameters=[parameter()], responses={"201": {}}), [BREAK, REVIEW]),
            ("opération retirée", base | {"paths": {}}, [BREAK]),
        ):
            with self.subTest(name):
                self.assertEqual(self.levels(base, new), expected)
        html = api(responses={"200": {"content": {"text/html": {}}}})
        self.assertEqual(self.levels(api(), html), [BREAK])
        schemes = api() | {"components": {"securitySchemes": {"cle": {"type": "apiKey"}}}}
        self.assertEqual(self.levels(api(), schemes), [REVIEW])

    def test_a_renamed_path_parameter_changes_nothing(self):
        def path(name):
            one = {"name": name, "in": "path", "required": True, "schema": TEXT}
            return api() | {"paths": {f"/x/{{{name}}}": {"parameters": [one], "get": {"responses": {}}}}}

        self.assertEqual(compare(path("id"), path("numero")), [])

    def test_references(self):
        ref = {"$ref": "#/components/schemas/A"}
        old = api(ref, schemas={"A": form(a=TEXT, suite=ref)})
        new = api(ref, schemas={"A": form(a=NUMBER, suite=ref)})
        self.assertEqual(compare(old, old), [])  # schéma récursif
        self.assertEqual([x["ou"] for x in compare(old, new)], ["POST /x requête.a"])
        for one in (old, new):  # un schéma partagé cite chaque opération touchée
            one["paths"]["/y"] = copy.deepcopy(one["paths"]["/x"])
        self.assertEqual(len(compare(old, new)), 2)
        hidden = api({"not": ref}, schemas={"A": TEXT})
        self.assertEqual([x["motif"] for x in compare(hidden, hidden)], ["not non analysé"])
        narrow = api({**ref, "maxLength": 3}, schemas={"A": TEXT})
        self.assertEqual(self.levels(api(ref, schemas={"A": TEXT}), narrow), [BREAK])

    def test_unreadable_contracts(self):
        good, ref = api(), {"$ref": "#/components/schemas/A"}
        for bad in (
            [],
            {"swagger": "2.0"},
            {"openapi": "3.1.0"},
            api(ref),
            api({"$ref": "autre.json#/A"}),
            api(ref, schemas={"A": ref}),
        ):
            with self.subTest(bad), self.assertRaises(ValueError):
                compare(bad if isinstance(bad, dict) and "paths" in bad else good, bad)


class RealContract(unittest.TestCase):
    """Mutations du contrat publié : une seule rupture voulue, rien d'autre."""

    def setUp(self):
        self.old = json.loads((ROOT / CONTRACT).read_text("utf-8"))
        self.new = copy.deepcopy(self.old)

    def test_unchanged(self):
        self.assertEqual(compare(self.old, self.new), [])

    def test_each_removed_operation_is_found(self):
        for path in self.old["paths"]:
            new = copy.deepcopy(self.old)
            count = len(new["paths"].pop(path))
            with self.subTest(path):
                self.assertEqual([x["motif"] for x in compare(self.old, new)], ["opération retirée"] * count)

    def test_new_required_field(self):
        schemas = self.new["components"]["schemas"]
        name = self.new["paths"]["/v1/chat"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        target = schemas[name["$ref"].rsplit("/", 1)[1]]
        target["properties"]["obligatoire"] = TEXT
        target.setdefault("required", []).append("obligatoire")
        found = compare(self.old, self.new)
        self.assertIn(
            {
                "gravite": BREAK,
                "ou": "POST /v1/chat requête.obligatoire",
                "motif": "champ devenu obligatoire",
            },
            found,
        )
        self.assertEqual({x["motif"] for x in found}, {"champ devenu obligatoire"})


class Command(unittest.TestCase):
    def run_it(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            return dsig.main(["api", "breaking", *args]), out.getvalue()

    def test_revisions(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "api.json"

            def git(*args):
                identity = ["-c", "user.name=essai", "-c", "user.email=essai@example.invalid"]
                subprocess.run(["git", "-C", name, *identity, *args], check=True, capture_output=True)  # noqa: S603, S607

            git("init", "-q")
            path.write_text(json.dumps(api(TEXT)), "utf-8")
            git("add", "-A")
            git("commit", "-qm", "un")
            args = ["--root", name, "--fichier", "api.json", "--base", "HEAD"]
            self.assertEqual(self.run_it(*args)[0], 0)
            path.write_text(json.dumps(api(NUMBER)), "utf-8")
            code, text = self.run_it(*args)
            self.assertEqual((code, json.loads(text)["ruptures"]), (1, 1))
            self.assertEqual(self.run_it(*args, "--revision", "HEAD")[0], 0)
            for bad in ("absente", "--output=x"):
                self.assertEqual(self.run_it(*args[:4], f"--base={bad}")[0], 2)
            path.write_text("{", "utf-8")
            self.assertEqual(self.run_it(*args)[0], 2)


if __name__ == "__main__":
    unittest.main()
