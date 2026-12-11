#!/usr/bin/env python3
# ruff: noqa: E501 - jeux de donnees textuels (phrases longues volontaires)
"""Q07 - Generation deterministe des jeux de tests metier (100 % synthetiques).

Toutes les entites (societes, personnes, references) sont fictives ; aucune
donnee client. Meme graine => memes fichiers (verifie par les tests).

  make_datasets.py --out tests/qualification/datasets
  make_datasets.py --render-pdf [--pdf-out DIR]   # factures PDF pour l'OCR (reportlab)
"""
from __future__ import annotations

import argparse
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

SEED = 20261208
SUPPLIERS = ["Kaloum Services SARL", "Batiment Niger Construction", "Fouta Fournitures SA", "Boke Transit Logistique",
             "Kankan Energie Distribution", "Matoto Informatique", "Dixinn Papeterie", "Simandou Pieces Auto",
             "Ratoma Telecom Solutions", "Labe Agro Industrie"]
CLIENTS = ["DSIG Consulting (fictif)", "Ecole Horizon (fictive)", "MineTest SA (fictive)", "Transports Demo SARL"]
ITEMS = [("Ramette papier A4", 45000), ("Cartouche toner", 650000), ("Pneu 315/80 R22.5", 4200000),
         ("Filtre a huile", 185000), ("Gasoil (litre)", 12000), ("Cable reseau Cat6 (m)", 9000),
         ("Prestation de maintenance", 2500000), ("Licence logicielle annuelle", 7800000),
         ("Chaise de bureau", 950000), ("Formation securite (jour)", 3500000)]
CATEGORIES = {
    "carburant": ["Plein gasoil camion {n}", "Achat de {q} litres de gasoil groupe electrogene",
                  "Carburant vehicule de service {n}", "Essence moto de liaison"],
    "maintenance": ["Vidange et filtres camion {n}", "Reparation climatisation bureau", "Remplacement pneus benne {n}",
                    "Entretien preventif groupe electrogene"],
    "fournitures": ["Ramettes de papier A4 x{q}", "Cartouches d'encre imprimante", "Stylos et classeurs",
                    "Petites fournitures de bureau"],
    "salaires": ["Salaire du mois chauffeur {n}", "Paie mensuelle personnel administratif", "Prime de rendement equipe {n}",
                 "Avance sur salaire technicien"],
    "loyer": ["Loyer bureau Kaloum mois {n}", "Location entrepot Matoto", "Bail mensuel agence de Kankan",
              "Loyer logement de fonction"],
    "telecom": ["Forfait internet fibre bureau", "Recharge credit telephonique flotte", "Abonnement mobile directeur",
                "Facture liaison satellite site minier"],
    "deplacements": ["Billet d'avion Conakry-Kankan", "Frais de mission a Boke", "Hotel mission audit {n} nuits",
                     "Taxi aeroport Gbessia"],
    "formation": ["Formation conduite defensive", "Seminaire comptabilite OHADA", "Certification securite chantier",
                  "Atelier Excel avance"],
}


def fmt_gnf(v: int) -> str:
    return f"{v:,}".replace(",", " ")


def invoices(rng: random.Random, n: int = 30) -> list[dict[str, Any]]:
    out = []
    for i in range(n):
        d = date(2026, 1, 1) + timedelta(days=rng.randrange(330))
        lines = []
        for _ in range(rng.randint(1, 4)):
            label, pu = rng.choice(ITEMS)
            q = rng.randint(1, 20)
            lines.append({"designation": label, "quantite": q, "prix_unitaire": pu, "montant": q * pu})
        ht = sum(x["montant"] for x in lines)
        tva = round(ht * 0.18)
        truth = {"numero": f"FAC-2026-{1000 + i:04d}", "date": d.isoformat(), "fournisseur": rng.choice(SUPPLIERS),
                 "client": rng.choice(CLIENTS), "total_ht": ht, "tva": tva, "total_ttc": ht + tva, "devise": "GNF"}
        sep = rng.choice(["  ", " ", "\t"])
        body = "\n".join(f"{x['designation']}{sep}{x['quantite']}{sep}{fmt_gnf(x['prix_unitaire'])}{sep}"
                         f"{fmt_gnf(x['montant'])}" for x in lines)
        text = (f"{truth['fournisseur']}\nRCCM GN.TCC.2026.B.{rng.randint(10000, 99999)} (fictif)\n"
                f"FACTURE N° {truth['numero']}\nDate : {d.strftime('%d/%m/%Y')}\nClient : {truth['client']}\n"
                f"Designation{sep}Qte{sep}P.U.{sep}Montant\n{body}\n"
                f"Total HT : {fmt_gnf(ht)} GNF\nTVA 18 % : {fmt_gnf(tva)} GNF\nTotal TTC : {fmt_gnf(ht + tva)} GNF\n"
                "Paiement a 30 jours.")
        out.append({"id": f"inv-{i:03d}", "synthetic": True, "text": text, "lines": lines, "expected": truth})
    return out


def tenders(rng: random.Random, n: int = 10) -> list[dict[str, Any]]:
    objets = ["fourniture de pneumatiques pour engins miniers", "construction d'un bloc de six salles de classe",
              "acquisition de materiel informatique", "maintenance de groupes electrogenes",
              "transport de minerai entre Boke et Kamsar", "fourniture de carburant pour vehicules administratifs"]
    out = []
    for i in range(n):
        pub = date(2026, 2, 1) + timedelta(days=rng.randrange(200))
        delai = rng.choice([21, 30, 45])
        limite = pub + timedelta(days=delai)
        caution = rng.choice([5, 10, 15, 25, 50]) * 1_000_000
        execution = rng.choice([3, 6, 9, 12])
        objet = rng.choice(objets)
        ref = f"AO-{2026}-{rng.randint(100, 999)}-FICTIF"
        text = (f"AVIS D'APPEL D'OFFRES OUVERT N° {ref}\nAutorite contractante : Agence fictive de demonstration {i}\n"
                f"Objet : {objet}.\nDate de publication : {pub.strftime('%d/%m/%Y')}.\n"
                f"Les offres doivent etre deposees au plus tard le {limite.strftime('%d/%m/%Y')} a 10h00.\n"
                f"Une garantie de soumission de {fmt_gnf(caution)} GNF est exigee.\n"
                f"Le delai d'execution est de {execution} mois.\nCriteres de qualification : chiffre d'affaires moyen "
                "des trois derniers exercices, deux marches similaires, attestation fiscale a jour.")
        out.append({"id": f"ao-{i:03d}", "synthetic": True, "text": text, "questions": [
            {"q": "Quelle est la date limite de depot des offres (JJ/MM/AAAA) ?",
             "expected": limite.strftime("%d/%m/%Y"), "check": "contains"},
            {"q": "Quel est le montant de la garantie de soumission en GNF (nombre seul) ?",
             "expected": caution, "check": "number"},
            {"q": "Quel est le delai d'execution en mois (nombre seul) ?", "expected": execution, "check": "number"},
            {"q": "Quelle est la reference de l'appel d'offres ?", "expected": ref, "check": "contains"},
        ]})
    return out


RAG_DOCS = [
    ("pol-carburant", "Politique carburant", "Chaque camion dispose d'une carte carburant plafonnee a 400 litres par "
     "semaine. Tout depassement doit etre justifie par le chef de site sous 48 heures."),
    ("pol-mission", "Frais de mission", "Les frais de mission sont rembourses sur justificatifs. L'indemnite journaliere "
     "est de 350 000 GNF a l'interieur du pays et l'hebergement est plafonne a 600 000 GNF par nuit."),
    ("proc-achat", "Procedure d'achat", "Tout achat superieur a 20 millions de GNF necessite trois devis et la "
     "validation du directeur financier. En dessous, un seul devis suffit."),
    ("proc-conges", "Conges", "Les salaries beneficient de 30 jours ouvrables de conges payes par an. Les demandes "
     "sont deposees au moins 15 jours a l'avance dans le logiciel RH."),
    ("maint-camion", "Maintenance camions", "La vidange des camions est effectuee toutes les 500 heures moteur. Les "
     "pneus sont controles chaque semaine et remplaces a 3 mm de profondeur de sculpture."),
    ("secu-site", "Securite sur site", "Le port du casque, des chaussures de securite et du gilet haute visibilite est "
     "obligatoire sur tout le site minier. Les visiteurs doivent etre accompagnes."),
    ("it-mdp", "Mots de passe", "Les mots de passe comportent au moins 14 caracteres et sont changes en cas de suspicion "
     "de compromission. L'authentification a deux facteurs est obligatoire pour la messagerie."),
    ("it-sauvegarde", "Sauvegardes informatiques", "Les serveurs sont sauvegardes chaque nuit a 2 heures. Une copie "
     "chiffree est envoyee hors site et un test de restauration est realise chaque mois."),
    ("ecole-notes", "Bulletins scolaires", "Les bulletins sont publies a la fin de chaque trimestre. La moyenne "
     "d'admission en classe superieure est de 10 sur 20."),
    ("ecole-frais", "Frais de scolarite", "Les frais de scolarite sont payables en trois tranches : octobre, janvier et "
     "avril. Une reduction de 10 % est accordee a partir du troisieme enfant inscrit."),
    ("fin-paiement", "Delais de paiement", "Les factures fournisseurs sont payees a 30 jours fin de mois. Les penalites "
     "de retard sont de 1 % par mois au-dela de l'echeance."),
    ("fin-caisse", "Caisse", "Le plafond de la caisse de menues depenses est de 5 millions de GNF. La caisse est "
     "arretee et controlee chaque vendredi."),
    ("rh-recrutement", "Recrutement", "Toute embauche fait l'objet d'une periode d'essai de trois mois renouvelable "
     "une fois pour les cadres."),
    ("geo-cartes", "Cartographie", "Les cartes sont produites en projection UTM zone 28N. Les donnees sont mises a jour "
     "chaque trimestre a partir des releves terrain."),
    ("code-route", "Permis de conduire", "L'examen theorique du code de la route comporte 40 questions. Il faut au moins "
     "35 bonnes reponses pour etre recu."),
    ("conformite-rgpd", "Donnees personnelles", "Les donnees personnelles des clients sont conservees cinq ans apres la "
     "fin de la relation commerciale puis supprimees ou anonymisees."),
]
RAG_QUESTIONS = [
    ("Combien de litres de carburant par semaine un camion peut-il consommer avec sa carte ?", "pol-carburant"),
    ("Quel est le plafond d'hebergement en mission ?", "pol-mission"),
    ("A partir de quel montant faut-il trois devis ?", "proc-achat"),
    ("Combien de jours de conges payes par an ?", "proc-conges"),
    ("Tous les combien d'heures fait-on la vidange des camions ?", "maint-camion"),
    ("Quels equipements de protection sont obligatoires sur le site ?", "secu-site"),
    ("Quelle est la longueur minimale d'un mot de passe ?", "it-mdp"),
    ("A quelle heure les serveurs sont-ils sauvegardes ?", "it-sauvegarde"),
    ("Quelle moyenne faut-il pour passer en classe superieure ?", "ecole-notes"),
    ("Quelle reduction pour le troisieme enfant inscrit ?", "ecole-frais"),
    ("Sous quel delai les fournisseurs sont-ils payes ?", "fin-paiement"),
    ("Quel est le plafond de la petite caisse ?", "fin-caisse"),
    ("Quelle est la duree de la periode d'essai ?", "rh-recrutement"),
    ("Quelle projection utilisent les cartes ?", "geo-cartes"),
    ("Combien de bonnes reponses pour reussir le code ?", "code-route"),
    ("Combien de temps conserve-t-on les donnees personnelles des clients ?", "conformite-rgpd"),
    ("Qui doit justifier un depassement de carburant ?", "pol-carburant"),
    ("A quel moment remplace-t-on les pneus ?", "maint-camion"),
    ("Un test de restauration est-il prevu ?", "it-sauvegarde"),
    ("En combien de tranches paie-t-on la scolarite ?", "ecole-frais"),
    ("Quelles sont les penalites de retard de paiement ?", "fin-paiement"),
    ("Quand la caisse est-elle controlee ?", "fin-caisse"),
    ("Faut-il la double authentification pour les courriels ?", "it-mdp"),
    ("Les visiteurs peuvent-ils circuler seuls sur le site ?", "secu-site"),
]


def expenses(rng: random.Random, per_cat: int = 8) -> list[dict[str, Any]]:
    out = []
    for cat, templates in CATEGORIES.items():
        for j in range(per_cat):
            label = rng.choice(templates).format(n=rng.randint(1, 30), q=rng.randint(5, 400))
            out.append({"id": f"dep-{cat}-{j}", "synthetic": True, "libelle": label,
                        "montant_gnf": rng.randint(5, 5000) * 1000, "expected": cat})
    rng.shuffle(out)
    return out


def forecast_series(rng: random.Random) -> list[dict[str, Any]]:
    out = []
    for k, (base, amp, trend) in enumerate([(100.0, 25.0, 0.8), (500.0, 60.0, -1.5), (50.0, 10.0, 0.2)]):
        vals = [round(base + trend * t + amp * math.sin(2 * math.pi * t / 12) + rng.gauss(0, amp * 0.08), 2)
                for t in range(54)]
        out.append({"id": f"serie-{k}", "synthetic": True, "frequency": "mensuelle", "season_length": 12,
                    "train": vals[:48], "horizon": 6, "expected": vals[48:]})
    return out


def anomaly_series(rng: random.Random) -> list[dict[str, Any]]:
    out = []
    for k in range(2):
        vals = [round(rng.gauss(32.0, 2.0), 2) for _ in range(200)]  # litres/100 km
        idx = sorted(rng.sample(range(10, 190), 6))
        for i in idx:
            vals[i] = round(vals[i] + rng.choice([-1, 1]) * rng.uniform(7, 20), 2)
        out.append({"id": f"camion-{k}", "synthetic": True, "unit": "L/100km", "values": vals, "expected": idx})
    return out


FRENCH = [
    {"id": "fr-relance", "prompt": "Redige en deux phrases un courriel poli de relance pour une facture impayee.",
     "must_include_any": ["facture"]},
    {"id": "fr-resume", "prompt": "Explique en trois phrases simples ce qu'est une sauvegarde chiffree.",
     "must_include_any": ["sauvegarde", "chiffr"]},
    {"id": "fr-conseil", "prompt": "Donne trois conseils pour reduire la consommation de carburant d'une flotte.",
     "must_include_any": ["carburant", "consommation"]},
    {"id": "fr-eleve", "prompt": "Ecris un court message aux parents pour annoncer la remise des bulletins.",
     "must_include_any": ["bulletin"]},
    {"id": "fr-ao", "prompt": "Quels documents faut-il generalement fournir pour repondre a un appel d'offres ?",
     "must_include_any": ["offre", "attestation", "dossier"]},
    {"id": "fr-securite", "prompt": "Rappelle en une phrase la regle du port du casque sur un chantier.",
     "must_include_any": ["casque"]},
    {"id": "fr-reformule", "prompt": "Reformule de facon professionnelle : 'le camion il est en panne depuis hier'.",
     "must_include_any": ["camion", "vehicule"]},
    {"id": "fr-excuse", "prompt": "Redige une phrase d'excuse pour un retard de livraison.",
     "must_include_any": ["retard", "excus"]},
]


def build() -> dict[str, list[dict[str, Any]]]:
    rng = random.Random(SEED)  # noqa: S311 - generation reproductible, non cryptographique
    return {
        "invoices": invoices(rng),
        "tenders": tenders(rng),
        "rag_corpus": [{"id": i, "synthetic": True, "title": t, "text": x} for i, t, x in RAG_DOCS],
        "rag_questions": [{"id": f"q-{n:02d}", "synthetic": True, "question": q, "expected_doc": d}
                          for n, (q, d) in enumerate(RAG_QUESTIONS)],
        "expenses": expenses(rng),
        "forecast": forecast_series(rng),
        "anomalies": anomaly_series(rng),
        "french": [{**x, "synthetic": True} for x in FRENCH],
    }


def write(out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, rows in build().items():
        p = out / f"{name}.jsonl"
        p.write_text("".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
                     encoding="utf-8", newline="\n")
        paths.append(p)
    return paths


def render_pdfs(out: Path) -> list[Path]:
    """Factures PDF (couche texte) et PNG (OCR reel) pour la chaine V05 ; non versionnees."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for inv in build()["invoices"]:
        p = out / f"{inv['id']}.pdf"
        c = canvas.Canvas(str(p), pagesize=A4, invariant=1)
        y = 800
        for line in inv["text"].splitlines():
            c.drawString(50, y, line.replace("\t", "    "))
            y -= 18
        c.save()
        paths.append(p)
        png = _render_png(inv["text"], out / f"{inv['id']}.png")
        if png:
            paths.append(png)
    return paths


def _render_png(text: str, path: Path) -> Path | None:
    """Image 150 dpi (A4) pour un vrai passage OCR ; None si Pillow absent."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    img = Image.new("L", (1240, 1754), 255)
    draw = ImageDraw.Draw(img)
    font = None
    for cand in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVuSans.ttf"):
        try:
            font = ImageFont.truetype(cand, 22)
            break
        except OSError:
            continue
    y = 80
    for line in text.splitlines():
        draw.text((80, y), line.replace("\t", "    "), fill=0, font=font or ImageFont.load_default())
        y += 34
    img.save(path)
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[2] / "tests/qualification/datasets"))
    ap.add_argument("--render-pdf", action="store_true")
    ap.add_argument("--pdf-out", default="state/qualification/pdf", help="hors depot (non versionne)")
    a = ap.parse_args()
    for p in write(Path(a.out)):
        print(p)
    if a.render_pdf:
        for p in render_pdfs(Path(a.pdf_out)):
            print(p)


if __name__ == "__main__":
    main()
