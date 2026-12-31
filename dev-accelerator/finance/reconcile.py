"""Rapprochement déterministe entre un relevé et des écritures. Ne modifie aucune écriture, ne déclenche rien.

Règle centrale : seule une référence commune permet un rapprochement automatique. Un même montant, même à
la même date, ne donne qu'une proposition à valider par une personne.
"""

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from .money import PRECISION, MontantInvalide, json_total, montant, total

NATURES = ("paiement", "facture", "frais", "remboursement", "avoir", "annulation")
AUTO, HUMAIN = "RAPPROCHE", "A_VALIDER"
CHAMPS = {"id", "tenant", "date", "montant", "devise", "reference", "nature", "statut", "annule"}


class AccesRefuse(PermissionError):
    """Écriture d'une autre organisation. Aucun détail n'est rendu."""


@dataclass(frozen=True)
class Ecriture:
    """Montant signé : positif pour une entrée d'argent, négatif pour une sortie."""

    id: str
    tenant: str
    date: date
    montant: Decimal
    devise: str = "GNF"
    reference: str = ""
    nature: str = "paiement"
    statut: str = "confirme"
    annule: str = ""

    def __post_init__(self):
        if not all(isinstance(x, str) and x.strip() for x in (self.id, self.tenant)):
            raise ValueError("identifiant et organisation requis")
        # « T1 » et « T1 » suivi d'un espace désignent la même écriture : jamais comptée deux fois.
        for champ in ("id", "annule"):
            object.__setattr__(self, champ, str(getattr(self, champ) or "").strip())
        if type(self.date) is not date:
            raise ValueError("date requise")
        if self.nature not in NATURES or self.statut not in ("confirme", "en_attente"):
            raise ValueError("nature ou statut inconnu")
        if bool(self.annule) != (self.nature == "annulation"):
            raise ValueError("une annulation, et elle seule, désigne l'écriture annulée")
        object.__setattr__(self, "montant", montant(self.montant, self.devise, negatif=True, zero=False))
        reference = " ".join(str(self.reference or "").split()).upper()
        utile = re.sub(r"[\W_]", "", reference)
        # « N/A », « VIREMENT », « 0000 » remplissent la case sans désigner une opération.
        precise = len(utile) >= 3 and re.search("[1-9]", utile)
        object.__setattr__(self, "reference", reference if precise else "")


def lire(ligne):
    """Écriture depuis un objet JSON. Un champ inconnu ou un nombre JSON à virgule est refusé."""
    if not isinstance(ligne, dict) or set(ligne) - CHAMPS:
        raise ValueError("champ inconnu")
    if not isinstance(ligne.get("montant"), str):
        raise MontantInvalide("montant attendu sous forme de texte décimal")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", str(ligne.get("date"))):
        raise ValueError("date attendue sous la forme AAAA-MM-JJ")
    try:
        jour = date.fromisoformat(ligne["date"])
    except ValueError:  # le message de Python citerait la valeur
        raise ValueError("date inexistante") from None
    try:
        return Ecriture(**ligne | {"date": jour})
    except TypeError:
        raise ValueError("champ absent ou de mauvais type") from None


def importer(existantes, nouvelles):
    """(liste fusionnée, nombre ignoré). Réimporter le même fichier ne change rien."""
    table, ignorees = {}, 0
    for ligne in (*existantes, *nouvelles):
        cle = ligne.tenant, ligne.id
        if cle in table:
            if table[cle] != ligne:
                raise ValueError("même identifiant, contenu différent : import refusé")
            ignorees += 1
        table[cle] = ligne
    return list(table.values()), ignorees


def _tri(lignes):
    return sorted(lignes, key=lambda x: (x.date, x.id))


def _groupe(type_, decision, releve=(), ecritures=(), motif=""):
    releve, ecritures = _tri(releve), _tri(ecritures)
    code = (releve or ecritures)[0].devise
    ecart = sum((x.montant for x in releve), Decimal(0)) - sum(x.montant for x in ecritures)
    return {
        "type": type_,
        "decision": decision,
        "releve": [x.id for x in releve],
        "ecritures": [x.id for x in ecritures],
        "devise": code,
        "ecart": json_total(ecart, code),
        "motif": motif,
    }


def _annulations(lignes, cote):
    """Paires annulation et original de montants opposés. Une annulation orpheline va à une personne."""
    table, groupes, prises = {x.id: x for x in lignes}, [], set()
    for ligne in _tri(x for x in lignes if x.nature == "annulation"):
        cible = table.get(ligne.annule)
        if (
            cible
            and cible.id not in prises
            and cible.nature != "annulation"
            and cible.statut == ligne.statut == "confirme"
            and (cible.devise, cible.montant) == (ligne.devise, -ligne.montant)
        ):
            prises |= {ligne.id, cible.id}
            groupes.append(_groupe("ANNULATION", AUTO, **{cote: [cible, ligne]}))
        else:
            prises.add(ligne.id)
            groupes.append(
                _groupe("ANNULATION_ORPHELINE", HUMAIN, **{cote: [ligne]}, motif="original introuvable")
            )
    return groupes, [x for x in lignes if x.id not in prises]


def _doublons(lignes, cote):
    """Même référence, montant, nature et date sous deux identifiants : jamais compté deux fois en silence."""
    table = defaultdict(list)
    for ligne in _tri(lignes):
        if ligne.reference:
            table[ligne.reference, ligne.montant, ligne.devise, ligne.nature, ligne.date].append(ligne)
    double = [x for groupe in table.values() for x in groupe[1:]]
    groupes = [
        _groupe("DOUBLON_SUSPECT", HUMAIN, **{cote: [x]}, motif="identique à une autre ligne") for x in double
    ]
    retirer = {x.id for x in double}
    return groupes, [x for x in lignes if x.id not in retirer]


def _par_reference(releve, ecritures, jours):
    recu, compte = sum(x.montant for x in releve), sum(x.montant for x in ecritures)
    dates = [x.date for x in (*releve, *ecritures)]
    ecart = recu - compte
    if (max(dates) - min(dates)).days > jours:
        return _groupe("DATE_ELOIGNEE", HUMAIN, releve, ecritures, "dates trop éloignées")
    if ecart:
        meme_sens = recu * compte > 0
        type_ = "PARTIEL" if meme_sens and abs(recu) < abs(compte) else "ECART"
        return _groupe(
            type_, HUMAIN, releve, ecritures, "reste dû" if type_ == "PARTIEL" else "montants différents"
        )
    if all(x.nature == "frais" for x in releve) != all(x.nature == "frais" for x in ecritures):
        return _groupe("NATURE_DIFFERENTE", HUMAIN, releve, ecritures, "des frais face à une autre opération")
    if len(releve) > 1 and len(ecritures) > 1:
        return _groupe("PLUSIEURS_A_PLUSIEURS", HUMAIN, releve, ecritures, "affectation à confirmer")
    if len(releve) == len(ecritures) == 1:
        return _groupe("EXACT", AUTO, releve, ecritures)
    return _groupe("UN_A_PLUSIEURS" if len(releve) == 1 else "PLUSIEURS_A_UN", AUTO, releve, ecritures)


def _par_montant(libres, jours):
    """Montant seul : isole les ensembles liés, puis propose. Jamais d'automatisme. Coût presque linéaire."""
    paquets, groupes = defaultdict(list), []
    for cote, lignes in libres.items():
        for ligne in lignes:
            paquets[ligne.devise, ligne.montant].append((ligne.date, ligne.id, cote, ligne))
    for _, paquet in sorted(paquets.items(), key=lambda x: x[0]):
        paquet.sort(key=lambda x: x[:3])
        parent = list(range(len(paquet)))

        def racine(n, parent=parent):
            while parent[n] != n:
                parent[n] = parent[parent[n]]
                n = parent[n]
            return n

        attente = {"releve": [], "ecritures": []}
        for n, (jour, _, cote, _) in enumerate(paquet):
            autre = "ecritures" if cote == "releve" else "releve"
            proches = [m for m in attente[autre] if (jour - paquet[m][0]).days <= jours]
            for m in proches:
                parent[racine(m)] = racine(n)
            attente[autre] = proches[
                -1:
            ]  # le plus récent suffit : les autres sont déjà dans le même ensemble
            attente[cote].append(n)
        lots = defaultdict(lambda: {"releve": [], "ecritures": []})
        for n, (_, _, cote, ligne) in enumerate(paquet):
            lots[racine(n)][cote].append(ligne)
        for lot in lots.values():
            if not lot["ecritures"]:
                groupes.append(_groupe("NON_RAPPROCHE", HUMAIN, **lot, motif="aucune écriture"))
            elif not lot["releve"]:
                groupes.append(_groupe("NON_RAPPROCHE", HUMAIN, **lot, motif="absent du relevé"))
            elif len(lot["releve"]) == len(lot["ecritures"]) == 1:
                groupes.append(
                    _groupe("PROPOSITION", HUMAIN, **lot, motif="même montant, sans référence commune")
                )
            else:
                groupes.append(_groupe("AMBIGU", HUMAIN, **lot, motif="plusieurs correspondances possibles"))
    return groupes


def rapprocher(tenant, releve, ecritures, *, jours=5):
    """Rapport complet. Chaque ligne est dans un groupe et un seul ; l'ordre d'entrée est sans effet."""
    with localcontext(PRECISION):  # l'application appelante a pu réduire la précision
        return _rapprocher(tenant, list(releve), list(ecritures), jours)


def _rapprocher(tenant, releve, ecritures, jours):
    if not isinstance(jours, int) or isinstance(jours, bool) or jours < 0:
        raise ValueError("fenêtre de dates invalide")
    if any(x.tenant != tenant for x in (*releve, *ecritures)):
        raise AccesRefuse("écriture hors de cette organisation")
    releve, _ = importer((), releve)
    ecritures, _ = importer((), ecritures)
    tout, groupes, restes = (releve, ecritures), [], {}
    for cote, lignes in (("releve", releve), ("ecritures", ecritures)):
        trouve, lignes = _annulations(lignes, cote)
        groupes += trouve
        for ligne in _tri(x for x in lignes if x.statut == "en_attente"):
            groupes.append(_groupe("EN_ATTENTE", HUMAIN, **{cote: [ligne]}, motif="non confirmé"))
        trouve, lignes = _doublons([x for x in lignes if x.statut == "confirme"], cote)
        groupes += trouve
        restes[cote] = lignes

    table = defaultdict(lambda: {"releve": [], "ecritures": []})
    for cote, lignes in restes.items():
        for ligne in lignes:
            if ligne.reference:
                table[ligne.devise, ligne.reference][cote].append(ligne)
    pris = set()
    for _, paire in sorted(table.items()):
        if paire["releve"] and paire["ecritures"]:
            groupes.append(_par_reference(**paire, jours=jours))
            pris |= {(cote, x.id) for cote, lignes in paire.items() for x in lignes}

    libres = {cote: [x for x in lignes if (cote, x.id) not in pris] for cote, lignes in restes.items()}
    groupes += _par_montant(libres, jours)
    totaux = []
    for code in sorted({x.devise for lignes in tout for x in lignes}):
        recu, compte = (sum((x.montant for x in lignes if x.devise == code), Decimal(0)) for lignes in tout)
        totaux.append(
            {
                "devise": code,
                "releve": json_total(recu, code),
                "ecritures": json_total(compte, code),
                "ecart": json_total(recu - compte, code),
            }
        )
    rapport = {
        "groupes": groupes,
        "totaux": totaux,
        "a_valider": sum(x["decision"] == HUMAIN for x in groupes),
    }
    controler(rapport, *tout)
    return rapport


def controler(rapport, releve, ecritures):
    """Invariants : rien de perdu, rien de compté deux fois, somme des écarts égale à l'écart total."""
    for cote, lignes in (("releve", releve), ("ecritures", ecritures)):
        vus = sorted(x for groupe in rapport["groupes"] for x in groupe[cote])
        if vus != sorted(x.id for x in lignes):
            raise ArithmeticError("ligne perdue ou comptée deux fois")
    for ligne in rapport["totaux"]:
        somme = sum(Decimal(x["ecart"]) for x in rapport["groupes"] if x["devise"] == ligne["devise"])
        if somme != Decimal(ligne["ecart"]):
            raise ArithmeticError("écart non expliqué")


def solde(tenant, ouverture, mouvements, cloture, code="GNF"):
    """Écart de clôture : clôture constatée moins clôture calculée. Zéro si la caisse est juste."""
    mouvements, _ = importer((), mouvements)  # un mouvement répété n'est compté qu'une fois
    if any(x.tenant != tenant for x in mouvements):
        raise AccesRefuse("écriture hors de cette organisation")
    if any(x.devise != code for x in mouvements):
        raise MontantInvalide("devise différente")
    with localcontext(PRECISION):
        calcul = montant(ouverture, code, negatif=True)
        calcul += sum(x.montant for x in mouvements if x.statut == "confirme")
        return total(montant(cloture, code, negatif=True) - calcul, code)


def equilibre(lignes, code="GNF"):
    """Écriture en partie double : au moins deux lignes, débit ou crédit, totaux égaux."""
    paires = [(montant(debit, code), montant(credit, code)) for debit, credit in lignes]
    if len(paires) < 2 or any(bool(debit) == bool(credit) for debit, credit in paires):
        return False
    with localcontext(PRECISION):
        return sum(x for x, _ in paires) == sum(x for _, x in paires)


def suggestion_ia(proposition, rapport):
    """Filtre une proposition d'IA, qui reste à valider : une IA ne crée, ne chiffre et ne valide rien."""
    if not isinstance(proposition, dict) or set(proposition) != {"releve", "ecritures", "explication"}:
        raise ValueError("forme refusée : releve, ecritures et explication seulement")
    texte = proposition["explication"]
    if not isinstance(texte, str) or not texte.strip() or len(texte) > 500:
        raise ValueError("explication refusée")
    ouverts = [x for x in rapport["groupes"] if x["decision"] == HUMAIN]
    choix = {}
    for cote in ("releve", "ecritures"):
        ids = proposition[cote]
        connus = {x for groupe in ouverts for x in groupe[cote]}
        if not isinstance(ids, list) or not ids or any(not isinstance(x, str) for x in ids):
            raise ValueError("identifiants refusés")
        if len(set(ids)) != len(ids) or not set(ids) <= connus:
            raise ValueError("transaction inconnue, déjà rapprochée ou répétée")
        choix[cote] = sorted(ids)
    choisis = set(choix["releve"]), set(choix["ecritures"])
    devises = {
        x["devise"] for x in ouverts if choisis[0] & set(x["releve"]) or choisis[1] & set(x["ecritures"])
    }
    if len(devises) != 1:
        raise ValueError("devises différentes")
    return choix | {"decision": HUMAIN, "origine": "ia", "explication": texte}


def charger(texte):
    """JSON strict : un nombre à virgule ou une constante NaN est refusé dès la lecture."""

    def refuse(_):
        raise MontantInvalide("nombre à virgule refusé : utiliser un texte décimal")

    def unique(paires):
        if len({nom for nom, _ in paires}) != len(paires):
            raise ValueError("champ répété")
        return dict(paires)

    return json.loads(texte, parse_float=refuse, parse_constant=refuse, object_pairs_hook=unique)
