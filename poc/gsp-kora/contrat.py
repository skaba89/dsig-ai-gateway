"""Contrat d'événement GSP -> Kora, version 1. Un refus cite un code, jamais la valeur reçue."""

import hashlib
import hmac
import json
import re
import uuid
from datetime import date, datetime

VERSION = "1"
TYPES = ("invoice.issued", "invoice.cancelled", "payment.recorded", "payment.reversed")
ORIGINE = {"invoice.cancelled": "invoice.issued", "payment.reversed": "payment.recorded"}
FRAIS = ("inscription", "scolarite", "cantine", "transport", "autre")
MODES = ("especes", "virement", "mobile_money", "carte", "cheque")
MONTANT_MAX = 10**13  # plafond d'une ligne dans Kora
TAILLE_MAX = 4096

ENVELOPPE = {
    "event_id", "type", "version", "tenant_id", "producer", "idempotency_key", "occurred_at", "payload",
}
COMMUN = {"currency", "amount", "business_date", "fee_type", "source_ref"}


class Refus(Exception):
    """Refus définitif : réessayer ne changera rien."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def reference(secret, tenant, famille, identifiant):
    """Référence opaque : sans le secret de GSP, elle ne ramène pas à l'opération."""
    texte = f"{tenant}|{famille}|{identifiant}".encode()
    return "r_" + hmac.new(secret, texte, hashlib.sha256).hexdigest()[:32]


def cle(tenant, type_, source_ref):
    return f"gsp:{tenant}:{type_}:{source_ref}"


def canonique(valeur):
    return json.dumps(valeur, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def empreinte(evenement):
    """Contenu métier seul : un renvoi peut changer d'heure, jamais de montant."""
    return hashlib.sha256(
        canonique({k: evenement[k] for k in ("type", "version", "tenant_id", "payload")}).encode()
    ).hexdigest()


def _sans_doublon(paires):
    resultat = dict(paires)
    if len(resultat) != len(paires):
        raise Refus("champ_en_double")
    return resultat


def _nombre(_):
    raise Refus("nombre_json")


def lire(texte):
    """Texte JSON -> événement vérifié. Tout nombre JSON est refusé : il deviendrait un flottant."""
    if not isinstance(texte, str) or len(texte.encode()) > TAILLE_MAX:
        raise Refus("taille")
    try:
        evenement = json.loads(
            texte, object_pairs_hook=_sans_doublon, parse_float=_nombre, parse_int=_nombre, parse_constant=_nombre
        )
    except (ValueError, RecursionError):
        raise Refus("json_invalide") from None
    verifier(evenement)
    return evenement


def _forme(motif, valeur):
    return isinstance(valeur, str) and re.fullmatch(motif, valeur, re.ASCII) is not None


def _uuid(valeur):
    try:
        return isinstance(valeur, str) and str(uuid.UUID(valeur)) == valeur
    except ValueError:
        return False


def _jour(valeur):
    try:
        return _forme(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", valeur) and bool(date.fromisoformat(valeur))
    except ValueError:
        return False


def _instant(valeur):
    try:
        return _forme(r"[0-9-]{10}T[0-9:]{8}Z", valeur) and bool(datetime.fromisoformat(valeur))
    except ValueError:
        return False


def verifier(e):
    if not isinstance(e, dict) or set(e) != ENVELOPPE:
        raise Refus("enveloppe")
    if e["version"] != VERSION:
        raise Refus("version_inconnue")
    if e["type"] not in TYPES:
        raise Refus("type_inconnu")
    if e["producer"] != "gsp":
        raise Refus("producteur")
    if not _uuid(e["event_id"]) or not _uuid(e["tenant_id"]):
        raise Refus("identifiant")
    if not _instant(e["occurred_at"]):
        raise Refus("horodatage")
    p = e["payload"]
    paiement = e["type"].startswith("payment.")
    if not isinstance(p, dict) or set(p) != (COMMUN | {"method"} if paiement else COMMUN):
        raise Refus("contenu")
    if p["currency"] != "GNF":
        raise Refus("devise")
    if not _forme(r"[1-9][0-9]{0,13}", p["amount"]) or int(p["amount"]) > MONTANT_MAX:
        raise Refus("montant")
    if not _jour(p["business_date"]):
        raise Refus("date_comptable")
    if p["fee_type"] not in FRAIS:
        raise Refus("type_de_frais")
    if paiement and p["method"] not in MODES:
        raise Refus("mode_de_paiement")
    if not _forme(r"r_[0-9a-f]{32}", p["source_ref"]):
        raise Refus("reference")
    if e["idempotency_key"] != cle(e["tenant_id"], e["type"], p["source_ref"]):
        raise Refus("cle_idempotence")
