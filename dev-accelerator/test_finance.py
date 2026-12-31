"""Finance : montants, corpus, invariants et oracle indépendant. Données inventées."""

import contextlib
import io
import json
import random
import tempfile
import unittest
from datetime import date
from decimal import Context, Decimal, localcontext
from fractions import Fraction
from pathlib import Path

from finance import money, qualify, reconcile
from finance.money import MontantInvalide, arrondir, json_montant, json_total, montant, repartir
from finance.reconcile import AccesRefuse, Ecriture, importer, rapprocher

JOUR = date(2026, 12, 10)


def ligne(ident, valeur, reference="", jour=10, **autres):
    return Ecriture(
        ident, autres.pop("tenant", "a"), date(2026, 12, jour), Decimal(valeur), reference=reference, **autres
    )


class Montants(unittest.TestCase):
    def test_accepted(self):
        for valeur, texte in ((0, "0"), ("1500", "1500"), (Decimal("1500.00"), "1500"), ("0", "0")):
            self.assertEqual(json_montant(montant(valeur)), texte)
        self.assertEqual(json_montant("-12.5", "EUR"), "-12.50")
        self.assertEqual(json_montant(Decimal("1E+3")), "1000")
        self.assertEqual(str(montant(Decimal("-0"), negatif=True)), "0")
        self.assertEqual(montant("9" * 18), Decimal("9" * 18))

    def test_refused(self):
        for valeur in (
            None,
            1.0,
            0.1,
            True,
            "",
            " 1",
            "1 000",
            "1,5",
            "1e3",
            "01",
            "+1",
            "-",
            "1.",
            "NaN",
            "٣",
            "1" * 70,
            b"1",
            10**18,
            "1" + "0" * 18,
            Decimal("NaN"),
            Decimal("Infinity"),
            Decimal("sNaN"),
            Decimal("1E+1000000"),
            Decimal("1E-1000100"),
            Decimal("1." + "0" * 60 + "1"),
            "0.5",
            Decimal("100.4"),
            "-1",
        ):
            with self.subTest(repr(valeur)), self.assertRaises(MontantInvalide) as erreur:
                montant(valeur)
            self.assertNotIn("100.4", str(erreur.exception))
        for options in ({"zero": False}, {"code": "ZZZ"}):
            with self.assertRaises(MontantInvalide):
                montant(0, **options)
        with self.assertRaises(MontantInvalide):
            montant("1.001", "EUR")
        with self.assertRaises(MontantInvalide):
            json_total(1.5)

    def test_rounding_is_always_named(self):
        cas = {
            "2.5": ("3", "2", "2", "3"),
            "3.5": ("4", "4", "3", "4"),
            "-2.5": ("-3", "-2", "-2", "-3"),
            "2.4": ("2", "2", "2", "3"),
        }
        regles = ("demi-superieur", "demi-pair", "inferieur", "superieur")
        for valeur, attendus in cas.items():
            vus = tuple(str(arrondir(Decimal(valeur), "GNF", regle)) for regle in regles)
            self.assertEqual(vus, attendus)
        # TVA de 18 % sur 1 234 567 : 222 222,06 exactement.
        self.assertEqual(arrondir(Decimal("1234567") * Decimal("0.18"), "GNF", "demi-superieur"), 222222)
        for valeur, regle in ((2.5, "demi-pair"), (Decimal(1), None), (Decimal("Infinity"), "inferieur")):
            with self.assertRaises(MontantInvalide):
                arrondir(valeur, "GNF", regle)

    def test_split_conserves_the_total(self):
        self.assertEqual(repartir(100, [1, 1, 1]), [34, 33, 33])
        self.assertEqual(repartir("-100", [1, 1, 1]), [-34, -33, -33])
        self.assertEqual(repartir("0.05", [1, 1], "EUR"), [Decimal("0.03"), Decimal("0.02")])
        self.assertEqual(repartir(7, [0, 1]), [0, 7])
        with self.assertRaises(MontantInvalide):
            repartir(7, [0, 0])
        hasard = random.Random(7)  # noqa: S311 - tirage reproductible
        for _ in range(300):
            total = hasard.randrange(10**17, 10**18)
            poids = [hasard.randrange(1, 10**6) for _ in range(hasard.randrange(1, 9))]
            parts = repartir(total, poids)
            self.assertEqual(sum(map(int, parts)), total)
            for part, un in zip(parts, poids, strict=True):
                self.assertLess(abs(Fraction(int(part)) - Fraction(total * un, sum(poids))), 1)

    def test_a_reduced_application_precision_has_no_effect(self):
        with localcontext(Context(prec=5)):
            self.assertEqual(json_montant("123456789012345678"), "123456789012345678")
            self.assertEqual(sum(map(int, repartir("123456789012345678", [1, 2, 4]))), 123456789012345678)
            rapport = rapprocher("a", [ligne("b", "123456789", "REF-9")], [ligne("e", "123456788", "REF-9")])
            self.assertEqual(rapport["totaux"][0]["ecart"], "1")
            self.assertEqual(reconcile.solde("a", "123456789", [ligne("m", "1")], "123456790"), 0)
            self.assertFalse(reconcile.equilibre([("1234567", 0), (0, "1234568")]))


class Corpus(unittest.TestCase):
    def test_every_scenario(self):
        lignes = qualify.corpus()
        self.assertGreaterEqual(len(lignes), 26)
        for cas in lignes:
            with self.subTest(cas["id"]):
                self.assertEqual(cas["observe"], cas["attendu"])

    def test_a_wrong_expectation_is_reported(self):
        table = json.loads(qualify.CORPUS.read_text("utf-8"))
        table["scenarios"] = table["scenarios"][:2]
        table["scenarios"][0]["attendu"][0]["ecart"] = "1"
        table["scenarios"][1]["releve"][0]["montant"] = "x"
        with tempfile.TemporaryDirectory() as dossier:
            chemin = Path(dossier) / "c.json"
            chemin.write_text(json.dumps(table), encoding="utf-8")
            self.assertEqual([x["statut"] for x in qualify.corpus(chemin)], ["FAIL", "FAIL"])


class Rapprochement(unittest.TestCase):
    def test_same_amount_is_never_enough(self):
        rapport = rapprocher("a", [ligne("b", "500")], [ligne("e", "500")])
        self.assertEqual((rapport["groupes"][0]["type"], rapport["a_valider"]), ("PROPOSITION", 1))

    def test_filler_references_never_match(self):
        for vide in ("N/A", "RAS", "-", "0000", "Néant", "X1", "Virement", "sans réf."):
            with self.subTest(vide):
                rapport = rapprocher("a", [ligne("b", "500", vide)], [ligne("e", "500", vide)])
                self.assertEqual(rapport["groupes"][0]["type"], "PROPOSITION")

    def test_fees_do_not_settle_a_payment(self):
        frais = ligne("e", "500", "REF-9", nature="frais")
        rapport = rapprocher("a", [ligne("b", "500", "REF-9")], [frais])
        self.assertEqual((rapport["groupes"][0]["type"], rapport["a_valider"]), ("NATURE_DIFFERENTE", 1))
        rapport = rapprocher("a", [ligne("b", "500", "REF-9", nature="frais")], [frais])
        self.assertEqual(rapport["groupes"][0]["type"], "EXACT")
        deux = [ligne(x, y, "REF-9", nature="frais") for x, y in (("e1", "300"), ("e2", "200"))]
        for cotes in (([ligne("b", "500", "REF-9")], deux), (deux, [ligne("b", "500", "REF-9")])):
            self.assertEqual(rapprocher("a", *cotes)["groupes"][0]["type"], "NATURE_DIFFERENTE")

    def test_reimport_changes_nothing(self):
        un, deux = ligne("b1", "500", "REF-9"), ligne("b2", "700", "REF-8")
        liste, ignorees = importer([un, deux], [un, deux])
        self.assertEqual((liste, ignorees), ([un, deux], 2))
        self.assertEqual(rapprocher("a", [un, un], [ligne("e", "500", "REF-9")])["totaux"][0]["ecart"], "0")
        with self.assertRaisesRegex(ValueError, "contenu différent"):
            importer([un], [ligne("b1", "501", "REF-9")])
        with self.assertRaisesRegex(ValueError, "contenu différent"):
            importer([un], [ligne("b1 ", "501", "REF-9")])
        autre = ligne("b1", "501", "REF-9", tenant="b")
        self.assertEqual(len(importer([un], [autre])[0]), 2)

    def test_tenants_never_mix(self):
        for cote in (0, 1):
            cotes = [[ligne("b", "500", "REF-9")], [ligne("e", "500", "REF-9")]]
            cotes[cote].append(ligne("x", "1", tenant="voisin"))
            with self.assertRaises(AccesRefuse) as erreur:
                rapprocher("a", *cotes)
            self.assertNotIn("voisin", str(erreur.exception))

    def test_cancellation_rules(self):
        vente = ligne("e1", "500")
        for changement in ({"valeur": "-400"}, {"annule": "e2"}, {"statut": "en_attente"}):
            options = {"valeur": "-500", "annule": "e1", "nature": "annulation"} | changement
            annulation = ligne("e2", options.pop("valeur"), **options)
            types = {x["type"] for x in rapprocher("a", [], [vente, annulation])["groupes"]}
            self.assertEqual(types, {"ANNULATION_ORPHELINE", "NON_RAPPROCHE"})
        deux = [ligne(x, "-500", nature="annulation", annule="e1") for x in ("e2", "e3")]
        types = sorted(x["type"] for x in rapprocher("a", [], [vente, *deux])["groupes"])
        self.assertEqual(types, ["ANNULATION", "ANNULATION_ORPHELINE"])

    def test_random_sets_against_an_independent_oracle(self):
        """Conservation recalculée en entiers, sans le moteur ; et l'ordre d'entrée ne change rien."""
        hasard = random.Random(20261230)  # noqa: S311 - tirage reproductible
        for tour in range(150):
            cotes = []
            for lettre in "be":
                cotes.append(
                    [
                        ligne(
                            f"{lettre}{i}",
                            str(hasard.choice((-1, 1)) * hasard.choice((500, 500, 700, 10**15, i + 1))),
                            hasard.choice(("", "", "REF-1", "REF-2", "REF-3")),
                            hasard.randrange(1, 28),
                            statut=hasard.choice(("confirme", "confirme", "en_attente")),
                        )
                        for i in range(hasard.randrange(0, 12))
                    ]
                )
            rapport = rapprocher("a", *cotes)
            for nom, lignes in zip(("releve", "ecritures"), cotes, strict=True):
                vus = [x for g in rapport["groupes"] for x in g[nom]]
                self.assertEqual(sorted(vus), sorted(x.id for x in lignes))
            attendu = sum(int(x.montant) for x in cotes[0]) - sum(int(x.montant) for x in cotes[1])
            self.assertEqual(sum(int(g["ecart"]) for g in rapport["groupes"]), attendu)
            table = {x.id: x for x in (*cotes[0], *cotes[1])}
            for groupe in rapport["groupes"]:
                if groupe["decision"] == "RAPPROCHE":
                    membres = [table[x] for x in (*groupe["releve"], *groupe["ecritures"])]
                    self.assertEqual(groupe["ecart"], "0")
                    self.assertEqual(len({x.reference for x in membres}), 1)
                    self.assertTrue(membres[0].reference)
                    self.assertEqual({x.statut for x in membres}, {"confirme"})
            if tour % 5 == 0:
                for lignes in cotes:
                    hasard.shuffle(lignes)
                self.assertEqual(rapprocher("a", *cotes), rapport)

    def test_amount_components(self):
        """Une chaîne de dates proches forme un seul ensemble ambigu, vérifié par une recherche naïve."""
        hasard = random.Random(3)  # noqa: S311 - tirage reproductible
        for _ in range(100):
            cotes = [[ligne(f"{c}{i}", "500", "", hasard.randrange(1, 29)) for i in range(5)] for c in "be"]
            reste, lots = {x.id: x for cote in cotes for x in cote}, set()
            while reste:
                lot = {min(reste)}
                while True:
                    plus = {
                        y
                        for y in reste
                        if any(x[0] != y[0] and abs((reste[x].date - reste[y].date).days) <= 5 for x in lot)
                    }
                    if plus <= lot:
                        break
                    lot |= plus
                lots.add(frozenset(lot))
                for x in lot:
                    del reste[x]
            vus = {frozenset(g["releve"] + g["ecritures"]) for g in rapprocher("a", *cotes)["groupes"]}
            self.assertEqual(vus, lots)

    def test_large_set_stays_fast(self):
        releve = [ligne(f"b{i}", "500", "", 1 + i % 28) for i in range(5000)]
        ecritures = [ligne(f"e{i}", "500", "", 1 + i % 28) for i in range(5000)]
        self.assertEqual(rapprocher("a", releve, ecritures)["groupes"][0]["type"], "AMBIGU")

    def test_broken_report_is_detected(self):
        cotes = [ligne("b", "500", "REF-9")], [ligne("e", "500", "REF-9")]
        rapport = rapprocher("a", *cotes)
        for champ, valeur in (("releve", []), ("releve", ["b", "b"]), ("ecart", "1")):
            faux = json.loads(json.dumps(rapport))
            faux["groupes"][0][champ] = valeur
            with self.assertRaises(ArithmeticError):
                reconcile.controler(faux, *cotes)

    def test_invalid_entries(self):
        for change in (
            {"id": " "},
            {"tenant": None},
            {"date": "2026-12-10"},
            {"nature": "don"},
            {"statut": "?"},
            {"annule": "x"},
            {"nature": "annulation"},
            {"montant": Decimal(0)},
            {"montant": 1.5},
        ):
            with self.subTest(change), self.assertRaises(ValueError):
                Ecriture(**{"id": "x", "tenant": "a", "date": JOUR, "montant": Decimal(1)} | change)
        for jours in (-1, True, 1.5):
            with self.assertRaises(ValueError):
                rapprocher("a", [], [], jours=jours)
        self.assertEqual(rapprocher("a", [], []), {"groupes": [], "totaux": [], "a_valider": 0})


class Comptes(unittest.TestCase):
    def test_cash_closing(self):
        mouvements = [ligne("m1", "35000"), ligne("m2", "-5000"), ligne("m3", "900", statut="en_attente")]
        self.assertEqual(reconcile.solde("a", "100000", mouvements, "130000"), 0)
        self.assertEqual(reconcile.solde("a", "100000", mouvements, "128000"), -2000)
        with self.assertRaises(MontantInvalide):
            reconcile.solde("a", "0", [ligne("m", "1", devise="EUR")], "1")
        with self.assertRaises(AccesRefuse):
            reconcile.solde("a", "0", [ligne("m", "1", tenant="b")], "1")
        self.assertEqual(reconcile.solde("a", "0", [ligne("m", "100"), ligne("m", "100")], "200"), 100)
        haut = "9" * 18
        self.assertEqual(reconcile.solde("a", "-" + haut, [], haut), 2 * int(haut))

    def test_double_entry(self):
        self.assertTrue(reconcile.equilibre([("1000", 0), (0, "600"), (0, "400")]))
        for lignes in ([("1000", 0), (0, "999")], [("5", "5"), ("1", 0)], [(0, 0), (0, 0)], [("1", 0)], []):
            self.assertFalse(reconcile.equilibre(lignes))


class IntelligenceArtificielle(unittest.TestCase):
    def setUp(self):
        self.rapport = rapprocher(
            "a", [ligne("b1", "5"), ligne("b2", "9", "REF-9")], [ligne("e1", "6"), ligne("e2", "9", "REF-9")]
        )

    def test_a_suggestion_stays_to_be_validated(self):
        avant = json.dumps(self.rapport)
        vu = reconcile.suggestion_ia(
            {"releve": ["b1"], "ecritures": ["e1"], "explication": "frais ?"}, self.rapport
        )
        self.assertEqual((vu["decision"], vu["origine"]), ("A_VALIDER", "ia"))
        self.assertEqual(json.dumps(self.rapport), avant)

    def test_refused_suggestions(self):
        bon = {"releve": ["b1"], "ecritures": ["e1"], "explication": "x"}
        for change in (
            {"releve": ["inventée"]},
            {"releve": ["b2"]},
            {"releve": ["b1", "b1"]},
            {"releve": []},
            {"releve": [3]},
            {"ecritures": "e1"},
            {"montant": "5"},
            {"decision": "RAPPROCHE"},
            {"explication": ""},
            {"explication": "x" * 501},
        ):
            with self.subTest(change), self.assertRaises(ValueError):
                reconcile.suggestion_ia(bon | change, self.rapport)
        with self.assertRaises(ValueError):
            reconcile.suggestion_ia("b1", self.rapport)
        mixte = rapprocher("a", [ligne("b1", "5")], [ligne("e1", "5", devise="EUR")])
        with self.assertRaisesRegex(ValueError, "devises"):
            reconcile.suggestion_ia(bon, mixte)


class Fichiers(unittest.TestCase):
    def lancer(self, *args):
        with (
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            return qualify.main([str(x) for x in args]), out.getvalue(), err.getvalue()

    def test_json_numbers_are_refused(self):
        self.assertEqual(reconcile.charger('{"a": 1}'), {"a": 1})
        for texte in ("[1.5]", "[NaN]", "[1e3]"):
            with self.assertRaises(MontantInvalide):
                reconcile.charger(texte)
        with self.assertRaisesRegex(ValueError, "répété"):
            reconcile.charger('[{"montant": "5", "montant": "6"}]')
        bon = {"id": "x", "tenant": "a", "date": "2026-12-10", "montant": "5"}
        for jour in ("Mme Fictive +224 000", "20261210", "2026-02-30"):
            with self.assertRaises(ValueError) as erreur:
                reconcile.lire(bon | {"date": jour})
            self.assertNotIn(jour, str(erreur.exception))
        with self.assertRaises(ValueError):
            reconcile.lire(bon | {"statut": []})
        self.assertEqual(reconcile.lire(bon).montant, 5)
        for change in ({"montant": 5}, {"inconnu": 1}, {"date": "hier"}, {"date": 3}):
            with self.assertRaises(ValueError):
                reconcile.lire(bon | change)
        for faux in ([], {"montant": "5"}, {"montant": "5", "date": "2026-12-10"}):
            with self.assertRaises(ValueError):
                reconcile.lire(faux)

    def test_command_line(self):
        code, out, _ = self.lancer("test")
        self.assertEqual((code, json.loads(out)["detail"]), (0, []))
        self.assertIn("F01", self.lancer("test", "--detail")[1])
        with tempfile.TemporaryDirectory() as dossier:
            releve, ecritures = Path(dossier) / "r.json", Path(dossier) / "e.json"
            un = {"id": "b", "tenant": "a", "date": "2026-12-10", "montant": "5", "reference": "REF-9"}
            releve.write_text(json.dumps([un]), encoding="utf-8")
            ecritures.write_text(json.dumps([un | {"id": "e"}]), encoding="utf-8")
            base = ("reconcile", "--releve", releve, "--ecritures", ecritures, "--tenant")
            self.assertEqual(self.lancer(*base, "a")[0], 0)
            code, _, err = self.lancer(*base, "b")
            self.assertEqual((code, "AccesRefuse" in err), (2, True))
            ecritures.write_text(json.dumps([un | {"id": "e", "montant": "4"}]), encoding="utf-8")
            self.assertEqual(self.lancer(*base, "a")[0], 1)
            self.assertEqual(self.lancer("validate", releve)[0], 0)
            releve.write_text(json.dumps([un]), encoding="utf-8-sig")
            self.assertEqual(self.lancer("validate", releve)[0], 0)
            releve.write_text("{}", encoding="utf-8")
            self.assertEqual(self.lancer("validate", releve)[0], 2)
            releve.write_text(json.dumps([un, un | {"montant": "secret-4711"}]), encoding="utf-8")
            code, out, _ = self.lancer("validate", releve)
            self.assertEqual((code, json.loads(out)["erreurs"][0]["ligne"]), (1, 2))
            self.assertNotIn("4711", out)
            releve.write_text("[1.5]", encoding="utf-8")
            self.assertEqual(self.lancer("validate", releve)[0], 2)

    def test_no_float_in_the_engine(self):
        import ast

        for chemin in Path(money.__file__).parent.glob("*.py"):
            for noeud in ast.walk(ast.parse(chemin.read_text("utf-8"))):
                if isinstance(noeud, ast.Constant):
                    self.assertNotIsInstance(noeud.value, float, chemin.name)
                if isinstance(noeud, ast.Name):
                    self.assertNotIn(noeud.id, ("float", "round"), chemin.name)


if __name__ == "__main__":
    unittest.main()
