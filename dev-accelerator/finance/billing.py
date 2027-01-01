"""Facturation des abonnements SaaS DSIG, selon les règles choisies le 2027-01-01.

- Forfait mensuel payé d'avance, par mois civil. Le premier mois est compté au prorata.
- Forfait plus cher : immédiat, la différence est due pour les jours restants. Sinon : au mois suivant.
- Impayé : relances 3 et 7 jours après l'échéance, suspension à 15 jours. Payer rétablit l'accès.
- Suspendu : plus aucune facture. Au retour, seuls les jours restants du mois sont dus.
- Remboursement : trop-perçu seulement, validé par une personne. Une résiliation ne rembourse rien.

Ce module calcule et propose. Il n'encaisse, ne rembourse, ne suspend et n'envoie rien. Taxes non traitées.
"""

import calendar
import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext

from devsec.skills import human

from .money import PRECISION, MontantInvalide, arrondir, montant, total
from .reconcile import AccesRefuse, Ecriture, importer

A_JOUR, RELANCE_1, RELANCE_2, SUSPENDU = "A_JOUR", "RELANCE_1", "RELANCE_2", "SUSPENDU"
SEUILS = ((15, SUSPENDU), (7, RELANCE_2), (3, RELANCE_1))  # jours après l'échéance
ARRONDI = "demi-superieur"  # au franc le plus proche, à confirmer par un comptable
_NOM = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")  # sans « / » : deux références ne se confondent jamais


class Refus(ValueError):
    """Opération contraire aux règles de facturation."""


@dataclass(frozen=True)
class Abonnement:
    tenant: str
    forfait: str
    prix: Decimal  # prix du mois en cours, même si le tarif change ensuite
    jour: date  # dernière opération ; son mois est déjà facturé
    devise: str = "GNF"
    prochain: str = ""  # forfait demandé pour le mois suivant
    fin: date | None = None  # dernier jour de service après résiliation
    suspendu: date | None = None


@dataclass(frozen=True)
class Facture:
    reference: str  # déterministe : refaire le calcul ne crée pas une seconde facture
    tenant: str
    forfait: str
    debut: date
    fin: date
    echeance: date
    montant: Decimal
    devise: str


def _mois(jour):
    """(premier, dernier) jour du mois."""
    if type(jour) is not date:
        raise Refus("date requise")
    return jour.replace(day=1), jour.replace(day=calendar.monthrange(jour.year, jour.month)[1])


def _prix(tarifs, forfait, devise):
    if not isinstance(forfait, str) or not _NOM.match(forfait) or forfait not in tarifs:
        raise Refus("forfait inconnu")
    return montant(tarifs[forfait], devise)


def _restant(prix, jour, devise):
    """Part du mois due à partir de ce jour, compris. Un seul arrondi, à la fin."""
    _, dernier = _mois(jour)
    with localcontext(PRECISION):
        return arrondir(prix * (dernier.day - jour.day + 1) / dernier.day, devise, ARRONDI)


def _facture(genre, abonnement, debut, valeur, emise=None):
    """None si rien n'est dû : une facture nulle ne pourrait jamais être soldée."""
    if not valeur:
        return None
    return Facture(
        reference=f"{genre}/{abonnement.tenant}/{debut:%Y-%m-%d}/{abonnement.forfait}".upper(),
        tenant=abonnement.tenant,
        forfait=abonnement.forfait,
        debut=debut,
        fin=_mois(debut)[1],
        echeance=emise or debut,
        montant=valeur,
        devise=abonnement.devise,
    )


def souscrire(tenant, forfait, jour, tarifs, *, precedent, devise="GNF"):
    """(abonnement, facture du premier mois, ou None s'il est gratuit).

    precedent : dernier abonnement de ce client, ou None. Obligatoire, pour ne pas facturer deux fois un mois.
    """
    if not isinstance(tenant, str) or not _NOM.match(tenant):
        raise Refus("organisation invalide")
    _mois(jour)
    if precedent:
        if precedent.tenant != tenant:
            raise AccesRefuse("abonnement d'une autre organisation")
        if not precedent.fin or jour <= precedent.fin:
            raise Refus("abonnement encore en service : changer ou reprendre")
    prix = _prix(tarifs, forfait, devise)
    abonnement = Abonnement(tenant, forfait, prix, jour, devise)
    return abonnement, _facture("ABO", abonnement, jour, _restant(prix, jour, devise))


def _en_cours(abonnement, jour):
    if _mois(jour)[0] != _mois(abonnement.jour)[0]:
        raise Refus("mois différent du dernier mois facturé")
    if jour < abonnement.jour:
        raise Refus("date antérieure à la dernière opération")


def changer(abonnement, forfait, jour, tarifs):
    """(abonnement, facture ou None). Redemander le forfait actuel annule une baisse en attente."""
    _en_cours(abonnement, jour)
    if abonnement.fin or abonnement.suspendu:
        raise Refus("abonnement résilié ou suspendu")
    prix = _prix(tarifs, forfait, abonnement.devise)
    if forfait == abonnement.forfait:
        return replace(abonnement, prochain="", jour=jour), None
    if prix <= abonnement.prix:
        return replace(abonnement, prochain=forfait, jour=jour), None
    with localcontext(PRECISION):
        ecart = prix - abonnement.prix
    nouveau = replace(abonnement, forfait=forfait, prix=prix, prochain="", jour=jour)
    return nouveau, _facture("HAUSSE", nouveau, jour, _restant(ecart, jour, abonnement.devise))


def resilier(abonnement, jour):
    """Service jusqu'à la fin du dernier mois facturé. Une seconde demande ne change rien."""
    if abonnement.fin:
        return abonnement
    if not abonnement.suspendu:  # un client suspendu n'est plus facturé : il peut partir à tout moment
        _en_cours(abonnement, jour)
    elif jour < abonnement.suspendu:
        raise Refus("date antérieure à la dernière opération")
    fin = _mois(abonnement.jour)[1]
    return replace(abonnement, fin=fin, jour=min(jour, fin))


def reprendre(abonnement, jour):
    """Annule une résiliation avant la fin du service, sans refacturer le mois déjà payé."""
    if not abonnement.fin:
        raise Refus("abonnement non résilié")
    if jour > abonnement.fin:
        raise Refus("service terminé : souscrire de nouveau")
    _en_cours(abonnement, jour)
    return replace(abonnement, fin=None, jour=jour)


def renouveler(abonnement, jour, tarifs, *, emise=None):
    """(abonnement, facture du mois de ce jour, ou None). Relançable chaque jour sans double facture.

    emise : jour réel d'émission, pour rattraper un mois passé. La facture est due ce jour-là : émise en
    retard, elle ne suspend personne aussitôt. Appeler suspendre avant, sinon un mois suspendu serait facturé.
    """
    emise = emise or jour
    if _mois(emise)[0] < _mois(jour)[0]:
        raise Refus("émission antérieure au mois facturé")
    premier, _ = _mois(jour)
    actuel, dernier = _mois(abonnement.jour)
    if premier < actuel:
        raise Refus("date antérieure à la dernière opération")
    if premier == actuel or abonnement.fin or abonnement.suspendu:
        return abonnement, None
    if premier != dernier + timedelta(1):
        raise Refus("un mois précédent n'a pas été facturé")
    nouveau = _suite(abonnement, premier, tarifs)
    return nouveau, _facture("ABO", nouveau, premier, nouveau.prix, emise=emise)


def _suite(abonnement, jour, tarifs):
    forfait = abonnement.prochain or abonnement.forfait
    prix = _prix(tarifs, forfait, abonnement.devise)
    return replace(abonnement, forfait=forfait, prix=prix, prochain="", jour=jour, suspendu=None)


def suspendre(abonnement, factures, ecritures, jour):
    """Arrête la facturation. Refusé tant que le retard n'atteint pas le seuil de suspension.

    Accepté aussi le mois suivant le dernier mois facturé : sinon il faudrait facturer ce mois pour suspendre.
    """
    if abonnement.suspendu:
        return abonnement
    dernier = _mois(abonnement.jour)[1]
    if _mois(jour)[0] != dernier + timedelta(1):
        _en_cours(abonnement, jour)
    if situation(abonnement.tenant, factures, ecritures, jour)["etat"] != SUSPENDU:
        raise Refus("retard insuffisant pour suspendre")
    return replace(abonnement, suspendu=jour, jour=min(jour, dernier))  # jour : toujours dans un mois facturé


def reactiver(abonnement, factures, ecritures, jour, tarifs):
    """(abonnement, facture ou None) une fois la dette réglée. Les mois de suspension ne sont pas dus."""
    if not abonnement.suspendu:
        raise Refus("abonnement non suspendu")
    premier, _ = _mois(jour)
    if jour < abonnement.suspendu:
        raise Refus("date antérieure à la dernière opération")
    factures = tuple(factures)
    if not factures:  # un oubli ferait passer la dette inaperçue
        raise Refus("factures du client requises")
    if situation(abonnement.tenant, factures, ecritures, jour)["impayees"]:
        raise Refus("dette non réglée")
    if premier == _mois(abonnement.jour)[0]:  # mois déjà facturé
        return replace(abonnement, suspendu=None, jour=jour), None
    if abonnement.fin:
        raise Refus("service terminé : souscrire de nouveau")
    nouveau = _suite(abonnement, jour, tarifs)
    return nouveau, _facture("ABO", nouveau, jour, _restant(nouveau.prix, jour, nouveau.devise))


def _origines(ecritures):
    """({identifiant: référence de facture}, {annulation: nature annulée}).

    Une annulation porte sur la facture de l'écriture qu'elle annule.
    """
    table, annulees, references = {x.id: x for x in ecritures}, set(), {}
    for x in ecritures:
        references[x.id] = x.reference
        if x.nature != "annulation":
            continue
        origine = table.get(x.annule)
        # copy_negate : exact quelle que soit la précision Decimal de l'appelant
        if not origine or origine.nature == "annulation" or origine.montant != x.montant.copy_negate():
            raise Refus("annulation sans écriture correspondante")
        if origine.statut != "confirme" or origine.date > x.date:
            raise Refus("annulation d'une écriture non confirmée")
        if x.annule in annulees:
            raise Refus("écriture annulée deux fois")
        annulees.add(x.annule)
        references[x.id] = origine.reference
    # Nature de l'écriture annulée, pour corriger le bon compte : dû ou payé.
    return references, {x.id: table[x.annule].nature for x in ecritures if x.annule}


def _comptes(tenant, factures, ecritures, jour):
    """({référence: [facture, dû, payé, impayée depuis]}, écritures sans facture connue), à cette date."""
    _mois(jour)
    ecritures, _ = importer((), ecritures)  # une écriture répétée n'est comptée qu'une fois
    if any(x.tenant != tenant for x in (*factures, *ecritures)):
        raise AccesRefuse("élément d'une autre organisation")
    comptes = {}
    for x in factures:
        if comptes.setdefault(x.reference, [x, x.montant, Decimal(0), x.echeance])[0] != x:
            raise Refus("même référence, facture différente")
    references, annulees = _origines(ecritures)
    perdues, soldees = [], {}
    for x in sorted(ecritures, key=lambda x: (x.date, x.id)):
        if x.nature != "annulation":
            if x.nature not in ("paiement", "remboursement", "avoir"):
                raise Refus("nature d'écriture refusée")
            if (x.montant > 0) != (x.nature == "paiement"):
                raise Refus("signe d'écriture refusé")
        if x.statut != "confirme" or x.date > jour:
            continue
        if references[x.id] not in comptes:
            perdues.append(x.id)
            continue
        compte = comptes[references[x.id]]
        if x.devise != compte[0].devise:
            raise MontantInvalide("devise différente")
        cle = references[x.id], x.date
        soldees.setdefault(cle, compte[2] >= compte[1])  # état avant les écritures de ce jour
        with localcontext(PRECISION):
            compte[1 if annulees.get(x.id, x.nature) == "avoir" else 2] += x.montant
        # Un paiement rejeté après coup relance le délai : jamais de suspension sans relance.
        compte[3] = max(x.date, compte[0].echeance) if soldees[cle] else compte[3]
    return comptes, perdues


def situation(tenant, factures, ecritures, jour):
    """État conseillé à cette date, d'après la plus ancienne facture non soldée. Ne suspend rien."""
    comptes, perdues = _comptes(tenant, tuple(factures), ecritures, jour)
    impayees = [(x, depuis) for x, du, paye, depuis in comptes.values() if paye < du and x.echeance <= jour]
    retard = max([0, *((jour - depuis).days for _, depuis in impayees)])
    return {
        "etat": next((etat for seuil, etat in SEUILS if retard >= seuil), A_JOUR),
        "retard_jours": retard,
        "impayees": sorted(x.reference for x, _ in impayees),
        "trop_percus": sorted(x.reference for x, du, paye, _ in comptes.values() if paye > du),
        # Avoir supérieur à la facture, ou remboursement d'un paiement rejeté ensuite : argent à récupérer.
        "anomalies": sorted(x.reference for x, du, paye, _ in comptes.values() if du < 0 or paye < 0),
        "non_affectees": perdues,  # paiement sans facture reconnue : à traiter par une personne
    }


def _ouvrir(facture, ecritures, jour, valide_par):
    """(écritures, dû, payé) avant une proposition. Refus si une opération encore ouverte peut les changer."""
    if not isinstance(valide_par, str) or not human(valide_par):
        raise Refus("validation par une personne requise")
    ecritures = tuple(ecritures)
    comptes, _ = _comptes(facture.tenant, [facture], ecritures, jour)
    references, _ = _origines(importer((), ecritures)[0])
    if any(
        x.nature != "paiement" and references[x.id] == facture.reference
        for x in ecritures
        if x.statut != "confirme" or x.date > jour
    ):
        raise Refus("une opération est déjà en attente sur cette facture")
    _, du, paye, _ = comptes[facture.reference]
    if du < 0:
        raise Refus("avoir supérieur à la facture : à vérifier par une personne")
    return ecritures, du, paye


def _proposer(nature, facture, ecritures, valeur, jour, valide_par):
    # Le rang rend l'identifiant stable : proposer deux fois avant d'enregistrer ne paie pas deux fois.
    rang = 1 + len({x.id for x in ecritures if x.nature == nature and x.reference == facture.reference})
    ecriture = Ecriture(
        f"{nature}/{facture.reference}/{rang}".upper(),
        facture.tenant,
        jour,
        valeur.copy_negate(),
        facture.devise,
        facture.reference,
        nature,
    )
    return {"ecriture": ecriture, "valide_par": valide_par.strip()}


def corriger(facture, ecritures, juste, jour, valide_par):
    """Avoir qui ramène une facture trop élevée à son montant juste. Ne rend pas d'argent à lui seul."""
    ecritures, du, _ = _ouvrir(facture, ecritures, jour, valide_par)
    juste = montant(juste, facture.devise)
    if juste >= du:
        raise Refus("un avoir ne peut que diminuer la facture")
    with localcontext(PRECISION):
        ecart = du - juste
    return _proposer("avoir", facture, ecritures, ecart, jour, valide_par)


def rembourser(facture, ecritures, jour, valide_par):
    """Remboursement du trop-perçu exact : double paiement, ou facture corrigée par un avoir."""
    ecritures, du, paye = _ouvrir(facture, ecritures, jour, valide_par)
    if paye <= du:
        raise Refus("aucun trop-perçu à rembourser")
    with localcontext(PRECISION):
        trop = total(paye - du, facture.devise)
    return _proposer("remboursement", facture, ecritures, trop, jour, valide_par)
