"""Corpus annote V23 : documents d'affaires guineens SYNTHETIQUES.

14 gabarits (2 par type + 2 « autre »), 3 instances chacun aux valeurs tirees
d'un generateur a graine fixe : 42 documents, rendus ensuite en PDF texte, en
scan (image, OCR Tesseract reel) et en DOCX par ``test_doc_eval.py``.

Limite assumee : gabarits et regles ont le meme auteur. Le score mesure la
non-regression et la robustesse a l'OCR, PAS la generalisation a des documents
reels ; seul un corpus DSIG reel annote le pourra.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta

MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre"]
COMPANIES = ["SOCIÉTÉ MINIÈRE DE BOKÉ SA", "GUINÉE BTP SARL", "KALOUM SERVICES SARLU",
             "FOUTA AGRO-INDUSTRIE SA", "NIMBA LOGISTIQUE SARL", "CONAKRY TECH SOLUTIONS"]
ITEMS = [("Gasoil (litres)", 12_500), ("Ciment CPJ 42,5 (sacs)", 85_000), ("Fer à béton 12 mm", 145_000),
         ("Ordinateur portable", 7_500_000), ("Prestation de maintenance", 2_250_000),
         ("Rame de papier A4", 65_000)]
CLIENTS = ["Ministère des Travaux Publics", "Kora Finance SA", "Hôpital régional de Kindia",
           "Mairie de Ratoma", "Université Gamal Abdel Nasser"]


@dataclass
class Doc:
    id: str
    kind: str
    lines: list[str]
    expected: dict[str, str] = field(default_factory=dict)


def gnf(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def dmy(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def longdate(d: date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


class _Values:
    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.company = rng.choice(COMPANIES)
        self.client = rng.choice(CLIENTS)
        self.d1 = date(2026, 1, 1) + timedelta(days=rng.randrange(0, 330))
        self.d2 = self.d1 + timedelta(days=rng.choice([15, 30, 45, 60]))
        self.nif = f"{rng.randrange(10**8, 10**9)}{rng.choice('ABCDEFGHJK')}"
        self.rccm = f"GN.TCC.{rng.randrange(2015, 2026)}.{rng.choice('AB')}.{rng.randrange(1, 99999):05d}"
        self.lines = []
        ht = 0
        for label, price in rng.sample(ITEMS, rng.randrange(1, 4)):
            qty = rng.randrange(1, 120)
            self.lines.append((label, qty, price))
            ht += qty * price
        self.ht = ht
        self.tva = round(ht * 0.18)
        self.ttc = self.ht + self.tva
        self.seq = rng.randrange(1, 999)

    def item_lines(self) -> list[str]:
        out = ["Désignation        Qté        Prix unitaire        Montant"]
        out += [f"{label}        {q}        {gnf(p)}        {gnf(q * p)}" for label, q, p in self.lines]
        return out


def facture_a(v: _Values) -> Doc:
    num = f"FA-{v.d1.year}-{v.seq:04d}"
    return Doc("", "facture", [
        v.company, f"NIF : {v.nif}        RCCM : {v.rccm}", "Tél : 622 45 18 90 - Conakry",
        f"FACTURE N° {num}", f"Date : {dmy(v.d1)}        Échéance : {dmy(v.d2)}",
        f"Client : {v.client}", *v.item_lines(),
        f"Total HT : {gnf(v.ht)}", f"TVA 18 % : {gnf(v.tva)}", f"Net à payer : {gnf(v.ttc)} GNF",
    ], {"numero": num, "date_document": v.d1.isoformat(), "date_echeance": v.d2.isoformat(),
        "montant_ht": str(v.ht), "tva": str(v.tva), "montant_ttc": str(v.ttc), "devise": "GNF",
        "nif": v.nif, "rccm": v.rccm})


def facture_b(v: _Values) -> Doc:
    num = f"{v.seq}/{v.d1.year}"
    return Doc("", "facture", [
        f"{v.company} - Kaloum, Conakry", f"Facture n° {num} du {dmy(v.d1)}",
        f"Référence client : CL-{v.seq + 1000}", f"Doit : {v.client}", *v.item_lines(),
        f"Montant HT        {gnf(v.ht)}", f"TVA (18%)        {gnf(v.tva)}",
        f"Montant TTC        {gnf(v.ttc)} GNF", f"À payer avant le {dmy(v.d2)}",
        "Arrêtée la présente facture à la somme indiquée ci-dessus.",
    ], {"numero": num, "date_document": v.d1.isoformat(), "date_echeance": v.d2.isoformat(),
        "montant_ht": str(v.ht), "tva": str(v.tva), "montant_ttc": str(v.ttc), "devise": "GNF"})


def devis_a(v: _Values) -> Doc:
    num = f"D-{v.d1.year}-{v.seq:03d}"
    return Doc("", "devis", [
        v.company, f"DEVIS N° {num}", f"Date : {dmy(v.d1)}", f"À l'attention de : {v.client}",
        *v.item_lines(), f"Total HT : {gnf(v.ht)}", f"TVA 18 % : {gnf(v.tva)}",
        f"Total TTC : {gnf(v.ttc)} GNF", "Validité de l'offre : 30 jours",
    ], {"numero": num, "date_document": v.d1.isoformat(), "montant_ht": str(v.ht), "tva": str(v.tva),
        "montant_ttc": str(v.ttc), "devise": "GNF"})


def devis_b(v: _Values) -> Doc:
    num = f"PF{v.seq:05d}"
    return Doc("", "devis", [
        f"FACTURE PRO FORMA N° {num}", v.company, f"Conakry, le {longdate(v.d1)}",
        f"Client : {v.client}", *v.item_lines(), f"Montant total : {gnf(v.ttc)} GNF",
        "Offre valable quarante-cinq jours.",
    ], {"numero": num, "date_document": v.d1.isoformat(), "montant_ttc": str(v.ttc), "devise": "GNF"})


def bc_a(v: _Values) -> Doc:
    num = f"BC-{v.d1.year}-{v.seq:04d}"
    return Doc("", "bon_de_commande", [
        v.client, f"BON DE COMMANDE N° {num}", f"Date de commande : {dmy(v.d1)}",
        f"Fournisseur : {v.company}", *v.item_lines(), f"Montant total : {gnf(v.ttc)} GNF",
        "Délai de livraison : 15 jours", "Signature et cachet de l'ordonnateur",
    ], {"numero": num, "date_document": v.d1.isoformat(), "montant_ttc": str(v.ttc), "devise": "GNF"})


def bc_b(v: _Values) -> Doc:
    num = f"{4000 + v.seq}/{v.d1.year}"
    return Doc("", "bon_de_commande", [
        "Bon de commande", f"Commande n° {num}", f"Date : {dmy(v.d1)}",
        f"Émetteur : {v.client}", f"Fournisseur retenu : {v.company}", *v.item_lines(),
        f"Total : {gnf(v.ttc)} GNF", "Lieu de livraison : magasin central",
    ], {"numero": num, "date_document": v.d1.isoformat(), "montant_ttc": str(v.ttc), "devise": "GNF"})


def dao_a(v: _Values) -> Doc:
    num = f"{v.seq:03d}/MTP/DNMP/{v.d1.year}"
    return Doc("", "dao", [
        "RÉPUBLIQUE DE GUINÉE", "DOSSIER D'APPEL D'OFFRES", f"DAO N° {num}",
        f"Autorité contractante : {v.client}", "Objet : travaux de réhabilitation de routes rurales",
        f"Date de publication : {dmy(v.d1)}",
        f"Date limite de dépôt des offres : {dmy(v.d2)} à 10 heures",
        f"Garantie de soumission : {gnf(v.seq * 100_000)} GNF",
        "Les offres seront ouvertes en présence des soumissionnaires.",
    ], {"numero": num, "date_document": v.d1.isoformat(), "date_limite_depot": v.d2.isoformat()})


def dao_b(v: _Values) -> Doc:
    num = f"AON/{v.d1.year}/{v.seq:03d}"
    return Doc("", "dao", [
        "Marchés publics - Avis d'appel d'offres", f"Appel d'offres ouvert national n° {num}",
        f"{v.client} sollicite des offres pour la fourniture de matériel informatique.",
        "Le dossier peut être consulté au secrétariat de la commission.",
        f"Les offres devront être remises au plus tard le {longdate(v.d2)} à 12 heures.",
        "Toute offre non accompagnée d'une garantie de soumission sera rejetée.",
    ], {"numero": num, "date_limite_depot": v.d2.isoformat()})


def contrat_a(v: _Values) -> Doc:
    return Doc("", "contrat", [
        "CONTRAT DE PRESTATION DE SERVICES", "Entre les soussignés :",
        f"{v.client}, ci-après dénommé le Client, d'une part,",
        f"et {v.company}, RCCM {v.rccm}, ci-après dénommé le Prestataire, d'autre part,",
        "Article 1 - Objet : maintenance du parc informatique.",
        f"Article 2 - Prix : le montant total de la prestation est fixé à {gnf(v.ttc)} GNF.",
        "Article 3 - Résiliation : préavis de trente jours.",
        f"Fait à Conakry, le {dmy(v.d1)}, en deux exemplaires originaux.",
    ], {"date_document": v.d1.isoformat(), "montant_ttc": str(v.ttc), "devise": "GNF", "rccm": v.rccm})


def contrat_b(v: _Values) -> Doc:
    return Doc("", "contrat", [
        "Contrat de bail à usage professionnel", "Il a été convenu ce qui suit entre les parties :",
        "Article premier : le bailleur donne à bail au preneur un local situé à Dixinn.",
        f"Loyer mensuel : {gnf(v.seq * 10_000)} francs guinéens, payable d'avance.",
        "Durée : deux ans renouvelables par tacite reconduction.",
        f"Conakry, le {longdate(v.d1)}",
    ], {"date_document": v.d1.isoformat()})


def releve_a(v: _Values) -> Doc:
    start = v.d1.replace(day=1)
    return Doc("", "releve_bancaire", [
        "BANQUE NATIONALE D'INVESTISSEMENT DE GUINÉE", "RELEVÉ DE COMPTE",
        f"Titulaire : {v.company}", f"IBAN : GN82 0001 {v.seq:04d} 0000 1234 5678 90",
        f"Période du {dmy(start)} au {dmy(start + timedelta(days=27))}",
        "Date        Libellé        Débit        Crédit",
        f"{dmy(start + timedelta(days=3))}        Virement reçu        -        {gnf(v.ttc)}",
        f"{dmy(start + timedelta(days=9))}        Frais de tenue de compte        {gnf(25_000)}        -",
        f"Solde au {dmy(start + timedelta(days=27))} : {gnf(v.ttc + v.ht)} GNF",
    ], {"date_document": start.isoformat()})


def releve_b(v: _Values) -> Doc:
    return Doc("", "releve_bancaire", [
        "Relevé bancaire mensuel", f"Compte n° 0{v.seq:03d}-55821-01 - {v.client}",
        f"Date d'édition : {dmy(v.d2)}", f"Ancien solde : {gnf(v.ht)} GNF",
        f"Total des crédits : {gnf(v.tva)}", "Total des débits : 0",
        f"Nouveau solde : {gnf(v.ht + v.tva)} GNF",
    ], {"date_document": v.d2.isoformat()})


def autre_a(v: _Values) -> Doc:
    return Doc("", "autre", [
        "Compte rendu de réunion", f"Réunion tenue le {dmy(v.d1)} à Conakry.",
        "Présents : direction générale, service informatique, service financier.",
        "Points abordés : calendrier de migration, formation des agents.",
        "Prochaine réunion à fixer.",
    ], {})


def autre_b(v: _Values) -> Doc:
    return Doc("", "autre", [
        "Lettre d'invitation", f"Madame, Monsieur, nous avons l'honneur de vous inviter le {longdate(v.d2)}",
        "à l'atelier de restitution des travaux de numérisation des archives.",
        "Veuillez agréer nos salutations distinguées.",
    ], {})


TEMPLATES = [facture_a, facture_b, devis_a, devis_b, bc_a, bc_b, dao_a, dao_b,
             contrat_a, contrat_b, releve_a, releve_b, autre_a, autre_b]
INSTANCES = 3
SEED = 20261209


def build() -> list[Doc]:
    rng = random.Random(SEED)
    docs = []
    for template in TEMPLATES:
        for n in range(INSTANCES):
            doc = template(_Values(rng))
            doc.id = f"{template.__name__}-{n + 1}"
            docs.append(doc)
    return docs
