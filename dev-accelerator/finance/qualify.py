"""Rejoue le corpus synthétique et rapproche deux fichiers JSON. Lecture seule."""

import argparse
import json
import sys
from pathlib import Path

from .money import MontantInvalide
from .reconcile import charger, lire, rapprocher

CORPUS = Path(__file__).resolve().parents[1] / "v50/FINANCIAL-SYNTHETIC-FIXTURES/rapprochement.json"
_COMPARES = ("type", "decision", "releve", "ecritures", "ecart", "devise")


def _cle(groupe):
    return json.dumps([groupe[x] for x in _COMPARES], ensure_ascii=False)


def corpus(chemin=CORPUS):
    """Une ligne par scénario : attendu écrit d'avance, observé, statut."""
    table, lignes = charger(Path(chemin).read_text("utf-8")), []
    for cas in table["scenarios"]:
        try:
            cotes = [[lire(x) for x in cas[cote]] for cote in ("releve", "ecritures")]
            rapport = rapprocher("dsig-essai", *cotes, jours=table["fenetre_jours"])
            vus = sorted(_cle(x) for x in rapport["groupes"])
        except (ValueError, ArithmeticError, PermissionError) as erreur:
            vus = [type(erreur).__name__]
        attendus = sorted(map(_cle, cas["attendu"]))
        lignes.append(
            {
                "id": cas["id"],
                "application": cas["application"],
                "regle": cas["regle"],
                "attendu": attendus,
                "observe": vus,
                "statut": "PASS" if vus == attendus else "FAIL",
            }
        )
    return lignes


def _lignes(chemin):
    lignes = charger(chemin.read_text("utf-8-sig"))
    if not isinstance(lignes, list):
        raise ValueError("liste attendue")
    return lignes


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig finance", description=__doc__)
    commandes = parser.add_subparsers(dest="action", required=True)
    un = commandes.add_parser("test", help="corpus synthétique")
    un.add_argument("--detail", action="store_true")
    un = commandes.add_parser("validate", help="contrôle la forme d'un fichier")
    un.add_argument("fichier", type=Path)
    un = commandes.add_parser("reconcile", help="rapport, sans aucune écriture")
    un.add_argument("--releve", type=Path, required=True)
    un.add_argument("--ecritures", type=Path, required=True)
    un.add_argument("--tenant", required=True)
    un.add_argument("--jours", type=int, default=5)
    args = parser.parse_args(argv)
    try:
        if args.action == "test":
            lignes = corpus()
            faux = [x for x in lignes if x["statut"] == "FAIL"]
            donnees = {"scenarios": len(lignes), "reussis": len(lignes) - len(faux)}
            donnees["detail"] = lignes if args.detail else faux
            code = int(bool(faux) or not lignes)
        elif args.action == "validate":
            lignes, erreurs = _lignes(args.fichier), []
            for rang, ligne in enumerate(lignes, 1):
                try:
                    lire(ligne)
                except ValueError as erreur:
                    erreurs.append({"ligne": rang, "motif": str(erreur)})
            donnees, code = {"lignes": len(lignes), "erreurs": erreurs}, int(bool(erreurs))
        else:
            cotes = [[lire(x) for x in _lignes(chemin)] for chemin in (args.releve, args.ecritures)]
            donnees = rapprocher(args.tenant, *cotes, jours=args.jours)
            code = int(bool(donnees["a_valider"]))
    except MontantInvalide as erreur:
        print(erreur, file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError) as erreur:  # le message pourrait citer les données
        print(f"contrôle impossible : {type(erreur).__name__}", file=sys.stderr)
        return 2
    print(json.dumps(donnees, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
