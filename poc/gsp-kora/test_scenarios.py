"""Scénarios S1 à S16 de l'essai E03. Élèves, comptes, clés et montants fictifs."""

import json
import os
import resource
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import contrat
import gsp
import recepteur
import psycopg
import pytest
from conftest import adresse
from kora.accounting.import_business import ImportCatalog, ImportPeriod

ECOLE_A = uuid.UUID("11111111-1111-4111-8111-111111111111")
ECOLE_B = uuid.UUID("22222222-2222-4222-8222-222222222222")
CLE_A, CLE_B = "cle-fictive-a", "cle-fictive-b"
SECRET_GSP, SECRET_LOT = b"secret-fictif-gsp", b"secret-fictif-lot"
JOUR = date(2027, 1, 15)
T0 = datetime(2027, 1, 15, 10, tzinfo=UTC)
NOMS = ("Aissatou Fictive", "Mamadou Exemple", "MAT-2027-0042")
# FICTIF : seul un expert-comptable peut fixer ces comptes.
COMPTES = {
    "journal": "GSP", "clients": "411900",
    "produits": {f: f"7069{i}0" for i, f in enumerate(contrat.FRAIS)},
    "tresorerie": {m: f"5719{i}0" for i, m in enumerate(contrat.MODES)},
}
NUMEROS = [COMPTES["clients"], *COMPTES["produits"].values(), *COMPTES["tresorerie"].values()]


def catalogue(ouvert=True, verrou=None, comptes=None):
    return ImportCatalog(
        journals={"GSP": True}, accounts=comptes or dict.fromkeys(NUMEROS, True),
        periods=[ImportPeriod(date(2027, 1, 1), date(2027, 12, 31), ouvert, verrou)],
    )


class Monde:
    def __init__(self, bases):
        self.gsp, self.kora = bases["gsp"], bases["kora"]
        recepteur.ajouter_cle(self.kora, CLE_A, ECOLE_A)
        recepteur.ajouter_cle(self.kora, CLE_B, ECOLE_B)
        self.lots = []

    def operation(self, type_="payment.recorded", montant="150000", **k):
        k = {"tenant": ECOLE_A, "eleve": NOMS[0], "frais": "scolarite", "jour": JOUR, "maintenant": T0} | k
        if type_.startswith("payment."):
            k.setdefault("mode", "especes")
        return gsp.enregistrer(self.gsp, SECRET_GSP, k.pop("tenant"), type_, montant=Decimal(montant), **k)

    def transport(self, texte, cle=CLE_A, maintenant=T0):
        return recepteur.recevoir(self.kora, cle, texte, maintenant)

    def envoyer(self, transport=None, maintenant=T0):
        return gsp.expedier(self.gsp, transport or self.transport, maintenant)

    def messages(self):
        return [x[0] for x in self.gsp.execute("SELECT message FROM outbox ORDER BY id")]

    def etats(self):
        return [x[0] for x in self.gsp.execute("SELECT etat FROM outbox ORDER BY id")]

    def lire(self, requete, tenant=ECOLE_A):
        with self.kora.transaction():
            recepteur.lier(self.kora, tenant)
            return self.kora.execute(requete).fetchall()

    def lot_approuve(self, jour=JOUR, tenant=ECOLE_A):
        lot = recepteur.preparer(self.kora, tenant, jour, "caissier", COMPTES)
        return recepteur.approuver(self.kora, tenant, lot, "directeur", SECRET_LOT)

    def transmettre(self, jour=JOUR):
        lot = self.lot_approuve(jour)
        recepteur.confirmer(self.kora, ECOLE_A, lot, "comptable", SECRET_LOT, catalogue())
        self.lots.append(lot)
        return lot

    def ecarts(self, debut=JOUR, fin=JOUR):
        return recepteur.rapprocher(self.kora, ECOLE_A, gsp.totaux(self.gsp, ECOLE_A, debut, fin), self.lots)


@pytest.fixture
def monde(bases):
    return Monde(bases)


def variante(texte, **payload):
    e = json.loads(texte)
    e["payload"] |= payload
    return contrat.canonique(e)


def test_s01_journee_normale(monde):
    for i in range(20):
        monde.operation("invoice.issued", str(100_000 + i), frais=contrat.FRAIS[i % 5])
    paiements = [
        monde.operation(montant=str(50_001 + i), mode=contrat.MODES[i % 5], frais=contrat.FRAIS[i % 5])
        for i in range(28)
    ]
    for i in (0, 7):
        monde.operation("payment.reversed", str(50_001 + i), mode=contrat.MODES[i % 5],
                        frais=contrat.FRAIS[i % 5], origine=paiements[i])
    assert monde.envoyer() == 50
    lot = monde.transmettre()
    assert lot["manifeste"]["evenements"] == "50"
    assert monde.ecarts() == []
    assert monde.lire("SELECT DISTINCT statut FROM brouillons") == [("DRAFT",)]
    assert monde.lire("SELECT ecriture FROM brouillons GROUP BY 1 HAVING sum(debit) <> sum(credit)") == []
    attendu = sum(50_001 + i for i in range(28)) - 50_001 - 50_008
    caisse = monde.lire("SELECT sum(debit) - sum(credit) FROM brouillons WHERE compte LIKE '5719%'")
    assert caisse == [(Decimal(attendu),)]


def test_rapprochement_voit_un_franc_d_ecart(monde):
    monde.operation()
    monde.envoyer()
    monde.transmettre()
    assert monde.ecarts() == []
    with monde.kora.transaction():
        recepteur.lier(monde.kora, ECOLE_A)
        monde.kora.execute("UPDATE brouillons SET debit = debit - 1 WHERE debit > 0")
    assert len(monde.ecarts()) == 1


def test_s02_meme_evenement_deux_fois(monde):
    monde.operation()
    texte = monde.messages()[0]
    assert monde.transport(texte) == "accepte"
    renvoi = json.loads(texte) | {"event_id": str(uuid.uuid4()), "occurred_at": "2027-01-15T11:00:00Z"}
    assert monde.transport(contrat.canonique(renvoi)) == "doublon"
    assert monde.lire("SELECT count(*), sum(montant) FROM evenements") == [(1, Decimal(150_000))]


def test_s02_envois_simultanes(monde):
    monde.operation()
    texte = monde.messages()[0]

    def envoi(_):
        with psycopg.connect(adresse("kora", "kora"), autocommit=True) as db:
            return recepteur.recevoir(db, CLE_A, texte, T0)

    with ThreadPoolExecutor(8) as groupe:
        resultats = list(groupe.map(envoi, range(16)))
    assert sorted(resultats) == ["accepte"] + ["doublon"] * 15


def test_s03_meme_cle_autre_montant(monde):
    monde.operation()
    texte = monde.messages()[0]
    monde.transport(texte)
    with pytest.raises(contrat.Refus, match="cle_reutilisee"):
        monde.transport(variante(texte, amount="150001"))
    assert monde.lire("SELECT montant FROM evenements") == [(Decimal(150_000),)]
    assert monde.kora.execute("SELECT code FROM refus").fetchall() == [("cle_reutilisee",)]


def _paiement_annule(monde, **annulation):
    origine = monde.operation()
    monde.operation("payment.reversed", origine=origine, **annulation)
    return monde.messages()


def test_s04_annulation_avant_encaissement(monde):
    encaissement, annulation = _paiement_annule(monde)
    assert monde.transport(annulation) == "en_attente"
    with pytest.raises(recepteur.LotRefuse, match="rien_a_transmettre"):
        recepteur.preparer(monde.kora, ECOLE_A, JOUR, "caissier", COMPTES)
    assert monde.transport(encaissement) == "accepte"
    assert monde.lire("SELECT DISTINCT etat FROM evenements") == [("ACCEPTE",)]
    monde.transmettre()
    assert monde.ecarts() == []


def test_s04_arrivees_simultanees(monde):
    def envoi(texte):
        with psycopg.connect(adresse("kora", "kora"), autocommit=True) as db:
            return recepteur.recevoir(db, CLE_A, texte, T0)

    for _ in range(20):
        _paiement_annule(monde)
    with ThreadPoolExecutor(8) as groupe:
        list(groupe.map(envoi, monde.messages()))
    assert monde.lire("SELECT etat, count(*) FROM evenements GROUP BY 1") == [("ACCEPTE", 40)]


def test_s04_origine_absente_puis_tardive(monde):
    encaissement, annulation = _paiement_annule(monde)
    monde.transport(annulation)
    assert recepteur.abandonner_attentes(monde.kora, ECOLE_A, T0 + timedelta(days=6)) == 0
    assert recepteur.abandonner_attentes(monde.kora, ECOLE_A, T0 + timedelta(days=7)) == 1
    assert monde.lire("SELECT etat, motif FROM evenements") == [("LETTRE_MORTE", "origine_absente")]
    monde.transport(encaissement)
    assert monde.lire("SELECT etat, count(*) FROM evenements GROUP BY 1") == [("ACCEPTE", 2)]


@pytest.mark.parametrize(
    ("annulation", "code"),
    [({"montant": "1"}, "annulation_differente"), ({"mode": "carte"}, "annulation_differente"),
     ({"jour": JOUR - timedelta(days=1)}, "annulation_anterieure")],
)
def test_s04_annulation_incoherente(monde, annulation, code):
    encaissement, fausse = _paiement_annule(monde, **annulation)
    monde.transport(encaissement)
    with pytest.raises(contrat.Refus, match=code):
        monde.transport(fausse)


def test_s04_annulation_incoherente_arrivee_avant(monde):
    encaissement, fausse = _paiement_annule(monde, montant="1")
    monde.transport(fausse)
    monde.transport(encaissement)
    assert monde.lire("SELECT type, etat, motif FROM evenements ORDER BY type") == [
        ("payment.recorded", "ACCEPTE", None), ("payment.reversed", "LETTRE_MORTE", "annulation_differente"),
    ]
    assert recepteur.preparer(monde.kora, ECOLE_A, JOUR, "x", COMPTES)["manifeste"]["annulations_en_attente"] == "1"


def test_s05_panne_du_recepteur(monde):
    for _ in range(5):
        monde.operation()
    recus = []

    def instable(texte):
        if len(recus) == 2:
            raise gsp.Indisponible()
        recus.append(monde.transport(texte))

    assert monde.envoyer(instable) == 2
    monde.operation()  # la caisse continue pendant la panne
    assert monde.etats().count("A_ENVOYER") == 4
    assert monde.envoyer(maintenant=T0 + timedelta(hours=1)) == 4
    assert monde.lire("SELECT count(*), sum(montant) FROM evenements") == [(6, Decimal(900_000))]


def test_s05_panne_pendant_l_ecriture(monde, monkeypatch):
    monde.operation()

    def panne(_):
        raise RuntimeError("panne simulée")

    with monkeypatch.context() as m:
        m.setattr(contrat, "empreinte", panne)
        with pytest.raises(RuntimeError):
            monde.envoyer()
    assert monde.lire("SELECT * FROM evenements") == []
    assert monde.etats() == ["A_ENVOYER"]
    assert monde.envoyer() == 1


@pytest.mark.parametrize("erreur", [gsp.Indisponible, KeyboardInterrupt])
def test_s06_accuse_perdu(monde, erreur):
    monde.operation()

    def sans_accuse(texte):
        monde.transport(texte)
        raise erreur()

    if erreur is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            monde.envoyer(sans_accuse)
    else:
        monde.envoyer(sans_accuse)
    assert monde.etats() == ["A_ENVOYER"]
    reponses = []
    monde.envoyer(lambda t: reponses.append(monde.transport(t)), T0 + timedelta(hours=1))
    assert reponses == ["doublon"]
    assert monde.lire("SELECT count(*) FROM evenements") == [(1,)]


def test_s07_lettre_morte_et_relance(monde):
    monde.operation()

    def absent(_):
        raise gsp.Indisponible()

    instant = T0
    for _ in range(gsp.ESSAIS_MAX):
        assert monde.etats() == ["A_ENVOYER"]
        monde.envoyer(absent, instant)
        instant += timedelta(hours=1)
    [(ident, motif)] = gsp.lettres_mortes(monde.gsp)
    assert motif == "indisponible"
    assert monde.envoyer(maintenant=instant) == 0
    assert gsp.relancer(monde.gsp, ident, "directeur", instant)
    assert monde.envoyer(maintenant=instant) == 1


def test_s08_autre_etablissement(monde):
    monde.operation(tenant=ECOLE_B)
    with pytest.raises(contrat.Refus, match="autre_etablissement"):
        monde.transport(monde.messages()[0])
    for ecole in (ECOLE_A, ECOLE_B):
        assert monde.lire("SELECT * FROM evenements", ecole) == []
    assert monde.kora.execute("SELECT tenant_id, code FROM refus").fetchall() == [(ECOLE_A, "autre_etablissement")]


def test_s08_lecture_et_lot_d_une_autre_ecole(monde):
    monde.operation()
    monde.envoyer()
    lot = monde.lot_approuve()
    for table in recepteur.TABLES_TENANT:
        assert monde.lire(f"SELECT * FROM {table}", ECOLE_B) == []
        assert monde.kora.execute(f"SELECT * FROM {table}").fetchall() == []  # sans établissement : rien
    with pytest.raises(recepteur.LotRefuse, match="autre_etablissement"):
        recepteur.confirmer(monde.kora, ECOLE_B, lot, "comptable", SECRET_LOT, catalogue())


@pytest.mark.parametrize(("role", "base"), [("gsp", "kora"), ("kora", "gsp")])
def test_s08_aucun_acces_a_la_base_de_l_autre(bases, role, base):
    with pytest.raises(psycopg.OperationalError, match="permission denied for database"):
        psycopg.connect(adresse(role, base))


def test_s09_cle_revoquee(monde):
    for _ in range(3):
        monde.operation()
    recepteur.revoquer(monde.kora, CLE_A)
    assert monde.envoyer() == 0
    assert monde.gsp.execute("SELECT DISTINCT etat, essais FROM outbox").fetchall() == [("A_ENVOYER", 0)]
    assert monde.lire("SELECT * FROM evenements") == []
    recepteur.ajouter_cle(monde.kora, "cle-fictive-a2", ECOLE_A)
    assert monde.envoyer(lambda t: monde.transport(t, "cle-fictive-a2")) == 3


@pytest.mark.parametrize(
    "montant",
    ['"150000.50"', '"150000.00"', '"-1"', '"0"', '"0150000"', '"1e5"', '" 1"', '"1 000"', '"\u0661"', '""', "null",
     "150000", "150000.0", "1e5", "NaN", "true", '"10000000000001"', '["1"]'],
)
def test_s10_montant_refuse(monde, montant):
    monde.operation()
    texte = monde.messages()[0]
    with pytest.raises(contrat.Refus):
        monde.transport(texte.replace('"amount":"150000"', f'"amount":{montant}'))
    assert monde.lire("SELECT * FROM evenements") == []
    assert monde.transport(texte) == "accepte"


def test_s10_centimes_encaisses_mais_bloques(monde):
    monde.operation(montant="150000.50")
    assert monde.gsp.execute("SELECT montant FROM operations").fetchone() == (Decimal("150000.50"),)
    [(ident, motif)] = gsp.lettres_mortes(monde.gsp)
    assert motif == "montant"
    assert not gsp.relancer(monde.gsp, ident, "directeur", T0)
    monde.operation()
    monde.envoyer()
    monde.transmettre()
    assert len(monde.ecarts()) == 1  # le rapprochement le montre


def test_s11_donnee_personnelle_refusee(monde):
    monde.operation()
    texte = monde.messages()[0]
    for nom in NOMS:
        for champ in json.loads(texte)["payload"]:
            with pytest.raises(contrat.Refus):
                monde.transport(variante(texte, **{champ: nom}))
        for champ in contrat.ENVELOPPE - {"payload"}:
            with pytest.raises(contrat.Refus):
                monde.transport(contrat.canonique(json.loads(texte) | {champ: nom}))
        with pytest.raises(contrat.Refus):
            monde.transport(variante(texte, eleve=nom))
        with pytest.raises(contrat.Refus):
            monde.transport(contrat.canonique(json.loads(texte) | {"note": nom}))
    assert monde.lire("SELECT * FROM evenements") == []


def test_s11_rien_de_personnel_ne_sort(monde):
    idents = [monde.operation(eleve=nom) for nom in NOMS]
    messages = monde.messages()
    monde.envoyer()
    sortie = json.dumps([messages, monde.transmettre()])
    sortie += str([monde.lire(f"SELECT * FROM {t}") for t in recepteur.TABLES_TENANT])
    for interdit in (*NOMS, *map(str, idents)):
        assert interdit not in sortie


def test_s12_meme_journee_deux_fois(monde):
    monde.operation()
    monde.envoyer()
    lot = monde.transmettre()
    with pytest.raises(recepteur.LotRefuse, match="rien_a_transmettre"):
        recepteur.preparer(monde.kora, ECOLE_A, JOUR, "caissier", COMPTES)
    with pytest.raises(recepteur.LotRefuse, match="confirmation_refusee"):
        recepteur.confirmer(monde.kora, ECOLE_A, lot, "comptable", SECRET_LOT, catalogue())
    assert monde.ecarts() == []


def test_s12_preparations_simultanees(monde):
    for _ in range(10):
        monde.operation()
    monde.envoyer()

    def preparation(_):
        with psycopg.connect(adresse("kora", "kora"), autocommit=True) as db:
            try:
                return recepteur.preparer(db, ECOLE_A, JOUR, "caissier", COMPTES)["manifeste"]["evenements"]
            except recepteur.LotRefuse as refus:
                return str(refus)

    with ThreadPoolExecutor(4) as groupe:
        assert sorted(groupe.map(preparation, range(4))) == ["10"] + ["rien_a_transmettre"] * 3


def test_s12_operation_tardive(monde):
    monde.operation()
    monde.envoyer()
    monde.transmettre()
    monde.operation(montant="7000")
    monde.envoyer()
    lendemain = JOUR + timedelta(days=1)
    lot = monde.transmettre(lendemain)
    assert lot["manifeste"]["tardifs"] == "1"
    assert lot["manifeste"]["groupes"][0]["jour"] == JOUR.isoformat()
    assert monde.ecarts(JOUR, lendemain) == []


@pytest.mark.parametrize(
    ("options", "code"),
    [({"ouvert": False}, "closed_fiscal_year"), ({"verrou": JOUR}, "locked_period"),
     ({"comptes": dict.fromkeys(NUMEROS, True) | {"411900": False}}, "inactive_account"),
     ({"comptes": dict.fromkeys(NUMEROS[1:], True)}, "unknown_account")],
)
def test_s13_refus_du_precontrole_kora(monde, options, code):
    monde.operation()
    monde.operation("invoice.issued")
    monde.envoyer()
    lot = monde.lot_approuve()
    with pytest.raises(recepteur.LotRefuse, match=code):
        recepteur.confirmer(monde.kora, ECOLE_A, lot, "comptable", SECRET_LOT, catalogue(**options))
    assert monde.lire("SELECT * FROM brouillons") == []
    recepteur.confirmer(monde.kora, ECOLE_A, lot, "comptable", SECRET_LOT, catalogue())


def test_s13_panne_au_milieu_des_brouillons(monde, monkeypatch):
    monde.operation()
    monde.operation("invoice.issued")
    monde.envoyer()
    lot = monde.lot_approuve()
    vrai, appels = recepteur._inserer, []

    def panne(db, valeurs):
        appels.append(1)
        if len(appels) == 3:
            raise RuntimeError("panne simulée")
        vrai(db, valeurs)

    with monkeypatch.context() as m:
        m.setattr(recepteur, "_inserer", panne)
        with pytest.raises(RuntimeError):
            recepteur.confirmer(monde.kora, ECOLE_A, lot, "comptable", SECRET_LOT, catalogue())
    assert monde.lire("SELECT * FROM brouillons") == []
    recepteur.confirmer(monde.kora, ECOLE_A, lot, "comptable", SECRET_LOT, catalogue())
    assert monde.lire("SELECT count(*) FROM brouillons") == [(4,)]


def test_s13_compte_non_fourni(monde):
    monde.operation()
    monde.envoyer()
    with pytest.raises(recepteur.LotRefuse, match="compte_manquant"):
        recepteur.preparer(monde.kora, ECOLE_A, JOUR, "caissier", COMPTES | {"tresorerie": {}})
    assert monde.lire("SELECT * FROM lots") == []


def test_s14_version_inconnue(monde):
    monde.operation()
    texte = monde.messages()[0].replace('"version":"1"', '"version":"2"')
    with pytest.raises(contrat.Refus, match="version_inconnue"):
        monde.transport(texte)


def test_s15_lot_modifie(monde):
    monde.operation()
    monde.envoyer()
    lot = monde.lot_approuve()
    manifeste = lot["manifeste"]
    faux = [lot | {"csv": lot["csv"].replace("150000", "150001")}, lot | {"signature": "0" * 64},
            {k: v for k, v in lot.items() if k != "signature"}]
    faux += [lot | {"manifeste": manifeste | {champ: "x"}} for champ in manifeste]
    for essai in faux:
        with pytest.raises(recepteur.LotRefuse, match="signature"):
            recepteur.confirmer(monde.kora, ECOLE_A, essai, "comptable", SECRET_LOT, catalogue())
    assert monde.lire("SELECT * FROM brouillons") == []


def test_s15_deux_personnes_exigees(monde):
    monde.operation()
    monde.envoyer()
    lot = recepteur.preparer(monde.kora, ECOLE_A, JOUR, "caissier", COMPTES)
    with pytest.raises(recepteur.LotRefuse, match="approbation_refusee"):
        recepteur.approuver(monde.kora, ECOLE_A, lot, "caissier", SECRET_LOT)
    lot = recepteur.approuver(monde.kora, ECOLE_A, lot, "directeur", SECRET_LOT)
    with pytest.raises(recepteur.LotRefuse, match="confirmation_refusee"):
        recepteur.confirmer(monde.kora, ECOLE_A, lot, "directeur", SECRET_LOT, catalogue())


def test_s16_dix_mille_evenements(monde):
    for i in range(10_000):
        monde.operation(montant=str(1_000 + i), mode=contrat.MODES[i % 5], frais=contrat.FRAIS[i % 4])
    depart = time.perf_counter()
    assert monde.envoyer() == 10_000
    envoi = time.perf_counter() - depart
    depart = time.perf_counter()
    lot = monde.transmettre()
    duree_lot = time.perf_counter() - depart
    assert lot["manifeste"]["evenements"] == "10000"
    assert monde.ecarts() == []
    assert monde.lire("SELECT sum(debit) FROM brouillons") == [(Decimal(sum(range(1_000, 11_000))),)]
    memoire = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    bilan = f"S16 : envoi {envoi:.1f} s, lot {duree_lot:.2f} s, mémoire maximale du processus {memoire:.0f} Mio"
    print(bilan)
    if chemin := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(chemin, "a") as f:
            f.write(bilan + "\n\n")
