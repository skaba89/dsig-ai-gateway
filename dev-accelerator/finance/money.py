"""Montants exacts. Aucun flottant, aucun arrondi implicite, aucune conversion silencieuse.

Un montant final en GNF est un entier. Les calculs intermédiaires restent en Decimal et ne deviennent un
montant que par arrondir(), où la règle est toujours nommée par l'appelant.
"""

import re
from decimal import (
    ROUND_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
    Context,
    Decimal,
    DecimalException,
    localcontext,
)

DECIMALES = {"GNF": 0, "XOF": 0, "EUR": 2, "USD": 2}
CUMUL = 36  # une somme de montants valides peut dépasser la limite d'un montant
CHIFFRES = 18  # tient dans NUMERIC(18, 0) pour le GNF, NUMERIC(20, 2) pour l'euro
REGLES = {
    "demi-superieur": ROUND_HALF_UP,
    "demi-pair": ROUND_HALF_EVEN,
    "inferieur": ROUND_DOWN,
    "superieur": ROUND_UP,
}
_TEXTE = re.compile(r"(-?)(0|[1-9][0-9]*)(?:\.([0-9]+))?\Z")
PRECISION = Context(prec=60)


class MontantInvalide(ValueError):
    """Le motif ne cite jamais la valeur reçue."""


def devise(code):
    if code not in DECIMALES:
        raise MontantInvalide("devise inconnue")
    return DECIMALES[code]


def _entre(valeur, code, chiffres=CHIFFRES):
    places = devise(code)
    if not valeur.is_finite():
        raise MontantInvalide("montant non fini")
    if abs(valeur.as_tuple().exponent) > 100:  # hors des bornes de Decimal, le calcul échoue ou rend zéro
        raise MontantInvalide("exposant hors limites")
    if len(valeur.as_tuple().digits) > 50:  # au-delà, la précision de calcul arrondirait sans le dire
        raise MontantInvalide("trop de chiffres")
    with localcontext(PRECISION):
        if valeur != valeur.to_integral_value() and -valeur.normalize().as_tuple().exponent > places:
            raise MontantInvalide(f"{places} décimale(s) au plus pour {code} : arrondi explicite requis")
        if abs(valeur) >= Decimal(10) ** chiffres:
            raise MontantInvalide("montant trop grand")
        # + 0 : le zéro négatif devient zéro.
        return valeur.quantize(Decimal(1).scaleb(-places)) + 0


def montant(valeur, code="GNF", *, negatif=False, zero=True):
    """Decimal exact depuis int, Decimal ou texte strict « -1234.50 ». negatif : signe moins accepté."""
    if valeur is None:
        raise MontantInvalide("montant absent")
    if isinstance(valeur, bool) or not isinstance(valeur, (int, Decimal, str)):
        raise MontantInvalide("type refusé : entier, Decimal ou texte requis")
    if isinstance(valeur, str) and (len(valeur) > 60 or not _TEXTE.match(valeur)):
        raise MontantInvalide("écriture de montant refusée")
    if isinstance(valeur, int) and abs(valeur) >= 10**CHIFFRES:
        raise MontantInvalide("montant trop grand")
    resultat = _entre(Decimal(valeur), code)
    if resultat < 0 and not negatif:
        raise MontantInvalide("montant négatif non autorisé ici")
    if resultat == 0 and not zero:
        raise MontantInvalide("montant nul non autorisé ici")
    return resultat


def arrondir(valeur, code, regle):
    """Seul passage d'un calcul intermédiaire à un montant. La règle vient du métier, jamais d'un défaut."""
    if not isinstance(valeur, Decimal) or regle not in REGLES:
        raise MontantInvalide("Decimal et règle d'arrondi nommée requis")
    try:
        with localcontext(PRECISION):
            return _entre(valeur.quantize(Decimal(1).scaleb(-devise(code)), rounding=REGLES[regle]), code)
    except DecimalException:
        raise MontantInvalide("arrondi impossible") from None


def repartir(total, poids, code="GNF"):
    """Partage exact : la somme des parts égale toujours le total. Restes aux plus forts, puis à l'ordre."""
    total = montant(total, code, negatif=True)
    poids = [int(montant(x, "GNF")) for x in poids]
    if not sum(poids):
        raise MontantInvalide("poids tous nuls")
    places, signe = devise(code), -1 if total < 0 else 1
    with localcontext(PRECISION):  # la suite se fait en entiers, dans la plus petite unité
        entier = int(abs(total).scaleb(places))
        parts = [divmod(entier * x, sum(poids)) for x in poids]
        reste = entier - sum(q for q, _ in parts)
        plus = set(sorted(range(len(parts)), key=lambda i: (-parts[i][1], i))[:reste])
        return [
            _entre(Decimal(signe * (q + (i in plus))).scaleb(-places), code) for i, (q, _) in enumerate(parts)
        ]


def json_montant(valeur, code="GNF"):
    """Texte décimal exact, sans exposant. Un nombre JSON serait relu en flottant par JavaScript."""
    return format(montant(valeur, code, negatif=True), "f")


def total(valeur, code="GNF"):
    """Somme de montants : même exactitude, limite plus haute."""
    if not isinstance(valeur, Decimal):
        raise MontantInvalide("Decimal requis")
    return _entre(valeur, code, CUMUL)


def json_total(valeur, code="GNF"):
    return format(total(valeur, code), "f")
