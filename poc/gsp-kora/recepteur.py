"""Faux récepteur côté Kora. Le précontrôle du CSV est le vrai code de Kora ; le reste est simulé.

L'établissement vient de la clé d'accès. Un événement est compté une fois, quel que soit l'ordre d'arrivée.
"""

import csv
import hashlib
import hmac
import io
from datetime import date, timedelta
from decimal import Decimal

from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row

import contrat
from gsp import AccesRefuse

COLONNES = ("journal", "ecriture", "date", "compte", "libelle", "debit", "credit")
DELAI_ATTENTE = timedelta(days=7)
TABLES_TENANT = ("evenements", "lots", "brouillons")
SCHEMA = """
CREATE TABLE cles(empreinte text PRIMARY KEY, tenant_id uuid NOT NULL, active boolean NOT NULL DEFAULT true);
CREATE TABLE refus(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, tenant_id uuid, code text NOT NULL,
    empreinte text NOT NULL, recu timestamptz NOT NULL);
CREATE TABLE lots(
    tenant_id uuid NOT NULL, numero text NOT NULL, jour date NOT NULL, auteur text NOT NULL, approbateur text,
    etat text NOT NULL CHECK (etat IN ('PREPARE','APPROUVE','CONFIRME')), sha256 text NOT NULL,
    PRIMARY KEY (tenant_id, numero));
CREATE TABLE evenements(
    cle text PRIMARY KEY, tenant_id uuid NOT NULL, type text NOT NULL, source_ref text NOT NULL,
    empreinte text NOT NULL, montant numeric(18,0) NOT NULL CHECK (montant > 0), jour date NOT NULL,
    frais text NOT NULL, mode text NOT NULL, recu timestamptz NOT NULL,
    etat text NOT NULL CHECK (etat IN ('ACCEPTE','EN_ATTENTE','LETTRE_MORTE')), motif text, lot text,
    FOREIGN KEY (tenant_id, lot) REFERENCES lots(tenant_id, numero), CHECK (lot IS NULL OR etat = 'ACCEPTE'));
CREATE INDEX par_reference ON evenements(tenant_id, source_ref);
CREATE TABLE brouillons(
    tenant_id uuid NOT NULL, lot text NOT NULL, ecriture text NOT NULL, ligne int NOT NULL, jour date NOT NULL,
    compte text NOT NULL, libelle text NOT NULL, debit numeric(18,0) NOT NULL, credit numeric(18,0) NOT NULL,
    statut text NOT NULL DEFAULT 'DRAFT' CHECK (statut = 'DRAFT'),
    PRIMARY KEY (tenant_id, ecriture, ligne), FOREIGN KEY (tenant_id, lot) REFERENCES lots(tenant_id, numero));
""" + "".join(
    f"""ALTER TABLE {t} ENABLE ROW LEVEL SECURITY; ALTER TABLE {t} FORCE ROW LEVEL SECURITY;
    CREATE POLICY etablissement ON {t} USING (tenant_id = nullif(current_setting('app.tenant', true), '')::uuid);
    """
    for t in TABLES_TENANT
)

LIBELLES = {
    "invoice.issued": "Factures", "invoice.cancelled": "Factures annulees",
    "payment.recorded": "Encaissements", "payment.reversed": "Encaissements annules",
}


class LotRefuse(Exception):
    pass


def lier(db, tenant):
    db.execute("SELECT set_config('app.tenant', %s, true)", (str(tenant),))


def ajouter_cle(db, cle, tenant):
    db.execute("INSERT INTO cles VALUES (%s,%s)", (hashlib.sha256(cle.encode()).hexdigest(), tenant))


def revoquer(db, cle):
    db.execute("UPDATE cles SET active=false WHERE empreinte=%s", (hashlib.sha256(cle.encode()).hexdigest(),))


def _refuser(db, tenant, code, texte, maintenant):
    """Trace sans contenu : un code et une empreinte."""
    with db.transaction():
        db.execute(
            "INSERT INTO refus(tenant_id,code,empreinte,recu) VALUES (%s,%s,%s,%s)",
            (tenant, code, hashlib.sha256(str(texte).encode()).hexdigest(), maintenant),
        )


def _ecart(origine, annulation):
    """Une annulation porte le même montant, les mêmes frais et le même mode, jamais avant l'origine."""
    if any(origine[k] != annulation[k] for k in ("montant", "frais", "mode")):
        return "annulation_differente"
    return "annulation_anterieure" if annulation["jour"] < origine["jour"] else None


def recevoir(db, cle, texte, maintenant):
    """Rend 'accepte', 'doublon' ou 'en_attente'. Lève AccesRefuse ou contrat.Refus."""
    with db.transaction():
        acces = db.execute(
            "SELECT tenant_id, active FROM cles WHERE empreinte=%s", (hashlib.sha256(cle.encode()).hexdigest(),)
        ).fetchone()
    if acces is None or not acces[1]:
        _refuser(db, acces and acces[0], "cle_refusee", texte, maintenant)
        raise AccesRefuse()
    tenant = acces[0]
    try:
        evenement = contrat.lire(texte)
        if evenement["tenant_id"] != str(tenant):
            raise contrat.Refus("autre_etablissement")
        return _ranger(db, tenant, evenement, maintenant)
    except contrat.Refus as refus:
        _refuser(db, tenant, refus.code, texte, maintenant)
        raise


def _ranger(db, tenant, e, maintenant):
    p = e["payload"]
    nouveau = {
        "montant": Decimal(p["amount"]), "jour": date.fromisoformat(p["business_date"]),
        "frais": p["fee_type"], "mode": p.get("method", ""),
    }
    with db.transaction():
        lier(db, tenant)
        # L'origine et son annulation peuvent arriver en même temps : une seule passe à la fois.
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{tenant}{p['source_ref']}",))
        cur = db.cursor(row_factory=dict_row)
        deja = cur.execute(
            "SELECT empreinte FROM evenements WHERE cle=%s", (e["idempotency_key"],)
        ).fetchone()
        if deja:
            if deja["empreinte"] != contrat.empreinte(e):
                raise contrat.Refus("cle_reutilisee")
            return "doublon"
        etat = "ACCEPTE"
        if e["type"] in contrat.ORIGINE:
            origine = cur.execute(
                "SELECT montant,jour,frais,mode FROM evenements WHERE tenant_id=%s AND source_ref=%s AND type=%s",
                (tenant, p["source_ref"], contrat.ORIGINE[e["type"]]),
            ).fetchone()
            if origine is None:
                etat = "EN_ATTENTE"
            elif ecart := _ecart(origine, nouveau):
                raise contrat.Refus(ecart)
        cur.execute(
            """INSERT INTO evenements(cle,tenant_id,type,source_ref,empreinte,montant,jour,frais,mode,recu,etat)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (e["idempotency_key"], tenant, e["type"], p["source_ref"], contrat.empreinte(e), nouveau["montant"],
             nouveau["jour"], nouveau["frais"], nouveau["mode"], maintenant, etat),
        )
        if e["type"] not in contrat.ORIGINE:
            # Une annulation arrivée trop tôt, même abandonnée, doit suivre : sinon la caisse serait trop haute.
            for annulation in cur.execute(
                """SELECT cle,montant,jour,frais,mode FROM evenements
                   WHERE tenant_id=%s AND source_ref=%s AND etat<>'ACCEPTE'""",
                (tenant, p["source_ref"]),
            ).fetchall():
                ecart = _ecart(nouveau, annulation)
                cur.execute(
                    "UPDATE evenements SET etat=%s, motif=%s WHERE cle=%s",
                    ("LETTRE_MORTE" if ecart else "ACCEPTE", ecart, annulation["cle"]),
                )
    return "en_attente" if etat == "EN_ATTENTE" else "accepte"


def abandonner_attentes(db, tenant, maintenant):
    with db.transaction():
        lier(db, tenant)
        return db.execute(
            """UPDATE evenements SET etat='LETTRE_MORTE', motif='origine_absente'
               WHERE etat='EN_ATTENTE' AND recu <= %s""",
            (maintenant - DELAI_ATTENTE,),
        ).rowcount


# --- Lot -----------------------------------------------------------------------------------------------------


def _ecriture(comptes, type_, frais, mode):
    """(compte débité, compte crédité). Une annulation inverse l'écriture d'origine."""
    try:
        if type_.startswith("invoice."):
            sens = (comptes["clients"], comptes["produits"][frais])
        else:
            sens = (comptes["tresorerie"][mode], comptes["clients"])
    except KeyError:
        raise LotRefuse("compte_manquant") from None
    return sens[::-1] if type_ in contrat.ORIGINE else sens


def _signature(secret, manifeste, contenu):
    texte = contrat.canonique({"manifeste": manifeste, "sha256": hashlib.sha256(contenu.encode()).hexdigest()})
    return hmac.new(secret, b"DSIG-GSP-KORA-LOT-V1\n" + texte.encode(), hashlib.sha256).hexdigest()


def preparer(db, tenant, jour, auteur, comptes):
    """Regroupe les événements non transmis jusqu'à `jour`. Un événement n'entre que dans un seul lot."""
    with db.transaction():
        lier(db, tenant)
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (str(tenant),))
        rang = db.execute("SELECT count(*) + 1 FROM lots WHERE jour=%s", (jour,)).fetchone()[0]
        numero = f"GSP-{jour:%Y%m%d}-{rang}"
        db.execute(
            "INSERT INTO lots(tenant_id,numero,jour,auteur,etat,sha256) VALUES (%s,%s,%s,%s,'PREPARE','')",
            (tenant, numero, jour, auteur),
        )
        pris = db.execute(
            "UPDATE evenements SET lot=%s WHERE lot IS NULL AND etat='ACCEPTE' AND jour<=%s", (numero, jour)
        ).rowcount
        if not pris:
            raise LotRefuse("rien_a_transmettre")
        groupes = db.cursor(row_factory=dict_row).execute(
            """SELECT jour::text, type, frais, mode, count(*) AS nombre, sum(montant)::text AS montant
               FROM evenements WHERE lot=%s GROUP BY 1,2,3,4 ORDER BY 1,2,3,4""",
            (numero,),
        ).fetchall()
        sortie = io.StringIO()
        ecrire = csv.writer(sortie, delimiter=";", lineterminator="\n").writerow
        ecrire(COLONNES)
        for i, g in enumerate(groupes, 1):
            g["ecriture"] = f"{numero}/{i:03}"
            detail = f"{g['frais']} {g['mode']}".strip()
            libelle = f"{LIBELLES[g['type']]} {detail} - lot {numero}"
            debit, credit = _ecriture(comptes, g["type"], g["frais"], g["mode"])
            ecrire((comptes["journal"], g["ecriture"], g["jour"], debit, libelle, g["montant"], "0"))
            ecrire((comptes["journal"], g["ecriture"], g["jour"], credit, libelle, "0", g["montant"]))
        en_attente = db.execute("SELECT count(*) FROM evenements WHERE etat<>'ACCEPTE'").fetchone()[0]
        contenu = sortie.getvalue()
        manifeste = {
            "version": "1", "tenant_id": str(tenant), "lot": numero, "jour": jour.isoformat(), "devise": "GNF",
            "evenements": str(pris), "groupes": [{k: str(v) for k, v in g.items()} for g in groupes],
            "tardifs": str(sum(g["nombre"] for g in groupes if g["jour"] < jour.isoformat())),
            "annulations_en_attente": str(en_attente),
        }
        db.execute(
            "UPDATE lots SET sha256=%s WHERE numero=%s", (hashlib.sha256(contenu.encode()).hexdigest(), numero)
        )
    return {"manifeste": manifeste, "csv": contenu}


def approuver(db, tenant, lot, acteur, secret):
    """Une autre personne que l'auteur approuve ; le lot est alors signé."""
    numero = lot["manifeste"]["lot"]
    with db.transaction():
        lier(db, tenant)
        fait = db.execute(
            """UPDATE lots SET etat='APPROUVE', approbateur=%s
               WHERE numero=%s AND etat='PREPARE' AND auteur<>%s AND sha256=%s""",
            (acteur, numero, acteur, hashlib.sha256(lot["csv"].encode()).hexdigest()),
        ).rowcount
        if not fait:
            raise LotRefuse("approbation_refusee")
    return lot | {"signature": _signature(secret, lot["manifeste"], lot["csv"])}


def _inserer(db, valeurs):
    db.execute(
        """INSERT INTO brouillons(tenant_id,lot,ecriture,ligne,jour,compte,libelle,debit,credit)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        valeurs,
    )


def confirmer(db, tenant, lot, acteur, secret, catalogue):
    """Vrai précontrôle de Kora, puis brouillons en une transaction : tout ou rien, jamais validés."""
    from kora.accounting.import_business import validate_import

    manifeste = lot["manifeste"]
    if not hmac.compare_digest(lot.get("signature", ""), _signature(secret, manifeste, lot["csv"])):
        raise LotRefuse("signature")
    if manifeste["tenant_id"] != str(tenant):
        raise LotRefuse("autre_etablissement")
    rapport = validate_import(lot["csv"].encode(), file_format="csv", catalog=catalogue)
    if not rapport.valid:
        raise LotRefuse("precontrole:" + ",".join(sorted({x.code for x in rapport.issues})))
    with db.transaction():
        lier(db, tenant)
        fait = db.execute(
            "UPDATE lots SET etat='CONFIRME' WHERE numero=%s AND etat='APPROUVE' AND approbateur<>%s",
            (manifeste["lot"], acteur),
        ).rowcount
        if not fait:
            raise LotRefuse("confirmation_refusee")
        try:
            for i, x in enumerate(csv.DictReader(io.StringIO(lot["csv"]), delimiter=";"), 1):
                _inserer(db, (tenant, manifeste["lot"], x["ecriture"], i, x["date"], x["compte"], x["libelle"],
                              x["debit"], x["credit"]))
        except UniqueViolation:
            raise LotRefuse("deja_importe") from None
    return rapport


def rapprocher(db, tenant, totaux_gsp, lots):
    """Compare GSP, lots et brouillons par groupe. Liste vide : aucun écart."""
    cote_lot, par_ecriture = {}, {}
    for lot in lots:
        for g in lot["manifeste"]["groupes"]:
            groupe = (g["jour"], g["type"], g["frais"], g["mode"])
            nombre, montant = cote_lot.get(groupe, (0, Decimal(0)))
            cote_lot[groupe] = (nombre + int(g["nombre"]), montant + Decimal(g["montant"]))
            par_ecriture[g["ecriture"]] = groupe
    brouillons = {}
    with db.transaction():
        lier(db, tenant)
        for ecriture, debit, credit in db.execute(
            "SELECT ecriture, sum(debit), sum(credit) FROM brouillons GROUP BY 1"
        ):
            groupe = par_ecriture.get(ecriture, ("inconnu", ecriture, "", ""))
            d, c = brouillons.get(groupe, (Decimal(0), Decimal(0)))
            brouillons[groupe] = (d + debit, c + credit)
    ecarts = []
    for groupe in sorted(set(totaux_gsp) | set(cote_lot) | set(brouillons)):
        gsp, envoye = totaux_gsp.get(groupe, (0, Decimal(0))), cote_lot.get(groupe, (0, Decimal(0)))
        debit, credit = brouillons.get(groupe, (Decimal(0), Decimal(0)))
        if gsp != envoye or debit != gsp[1] or credit != gsp[1]:
            ecarts.append(groupe)
    return ecarts
