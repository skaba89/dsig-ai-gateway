"""Faux GSP : l'opération et son événement sont écrits ensemble, puis envoyés à part.

Une panne de Kora ne bloque jamais un encaissement. Un montant que le contrat refuse est encaissé quand même ;
son événement part en lettre morte pour être traité par une personne.
"""

import sys
import uuid
from datetime import timedelta
from pathlib import Path

from psycopg.rows import dict_row

import contrat

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dev-accelerator"))
from finance.money import MontantInvalide, json_montant  # noqa: E402

ESSAIS_MAX = 5
SCHEMA = """
CREATE TABLE operations(
    id uuid PRIMARY KEY, tenant_id uuid NOT NULL, type text NOT NULL, origine uuid REFERENCES operations(id),
    eleve text NOT NULL, montant numeric(14,2) NOT NULL CHECK (montant > 0), frais text NOT NULL, mode text,
    jour date NOT NULL);
CREATE UNIQUE INDEX une_annulation ON operations(origine);
CREATE TABLE outbox(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, operation_id uuid NOT NULL UNIQUE REFERENCES operations(id),
    tenant_id uuid NOT NULL, message text, etat text NOT NULL
        CHECK (etat IN ('A_ENVOYER','ENVOYE','LETTRE_MORTE')),
    essais int NOT NULL DEFAULT 0, prochain timestamptz NOT NULL, motif text, relance_par text,
    CHECK (message IS NOT NULL OR etat = 'LETTRE_MORTE'));
CREATE INDEX a_envoyer ON outbox(id) WHERE etat = 'A_ENVOYER';
"""


class Indisponible(Exception):
    """Récepteur absent ou réponse perdue : à réessayer."""


class AccesRefuse(Exception):
    """Clé révoquée : toute la file attend, aucun essai n'est consommé."""


def enregistrer(db, secret, tenant, type_, *, eleve, montant, frais, jour, maintenant, mode=None, origine=None):
    """Une transaction : l'opération et l'événement existent ensemble, ou pas du tout."""
    ident = uuid.uuid4()
    famille = type_.split(".")[0]
    payload = {
        "currency": "GNF", "business_date": jour.isoformat(), "fee_type": frais,
        "source_ref": contrat.reference(secret, tenant, famille, origine or ident),
    }
    if famille == "payment":
        payload["method"] = mode
    message, motif = None, None
    try:
        payload["amount"] = json_montant(montant)
        evenement = {
            "event_id": str(uuid.uuid4()), "type": type_, "version": contrat.VERSION, "tenant_id": str(tenant),
            "producer": "gsp", "idempotency_key": contrat.cle(tenant, type_, payload["source_ref"]),
            "occurred_at": maintenant.strftime("%Y-%m-%dT%H:%M:%SZ"), "payload": payload,
        }
        contrat.verifier(evenement)
        message = contrat.canonique(evenement)
    except MontantInvalide:
        motif = "montant"
    except contrat.Refus as refus:
        motif = refus.code
    with db.transaction():
        db.execute(
            "INSERT INTO operations VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (ident, tenant, type_, origine, eleve, montant, frais, mode, jour),
        )
        db.execute(
            "INSERT INTO outbox(operation_id,tenant_id,message,etat,prochain,motif) VALUES (%s,%s,%s,%s,%s,%s)",
            (ident, tenant, message, "A_ENVOYER" if message else "LETTRE_MORTE", maintenant, motif),
        )
    return ident


def expedier(db, transport, maintenant, limite=100_000):
    """Envoie la file dans l'ordre. Une transaction par événement : un arrêt brutal ne perd que l'accusé."""
    envoyes = 0
    for _ in range(limite):
        with db.transaction():
            ligne = db.execute(
                """SELECT id, message, essais FROM outbox WHERE etat='A_ENVOYER' AND prochain <= %s
                   ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED""",
                (maintenant,),
            ).fetchone()
            if ligne is None:
                break
            ident, message, essais = ligne
            try:
                transport(message)
            except AccesRefuse:
                break
            except contrat.Refus as refus:
                db.execute("UPDATE outbox SET etat='LETTRE_MORTE', motif=%s WHERE id=%s", (refus.code, ident))
            except Indisponible:
                essais += 1
                db.execute(
                    "UPDATE outbox SET essais=%s, etat=%s, motif='indisponible', prochain=%s WHERE id=%s",
                    (essais, "LETTRE_MORTE" if essais >= ESSAIS_MAX else "A_ENVOYER",
                     maintenant + timedelta(minutes=2**essais), ident),
                )
            else:
                db.execute("UPDATE outbox SET etat='ENVOYE', motif=NULL WHERE id=%s", (ident,))
                envoyes += 1
    return envoyes


def lettres_mortes(db):
    return db.execute("SELECT id, motif FROM outbox WHERE etat='LETTRE_MORTE' ORDER BY id").fetchall()


def relancer(db, ident, acteur, maintenant):
    """Relance décidée par une personne. Un événement sans message doit d'abord être corrigé à la source."""
    with db.transaction():
        return db.execute(
            """UPDATE outbox SET etat='A_ENVOYER', essais=0, prochain=%s, relance_par=%s
               WHERE id=%s AND etat='LETTRE_MORTE' AND message IS NOT NULL""",
            (maintenant, acteur, ident),
        ).rowcount == 1


def totaux(db, tenant, debut, fin):
    """Vérité de GSP : lue dans les opérations, pas dans la file d'envoi."""
    lignes = db.cursor(row_factory=dict_row).execute(
        """SELECT jour::text, type, frais, coalesce(mode,'') AS mode, count(*) AS nombre, sum(montant) AS montant
           FROM operations WHERE tenant_id=%s AND jour BETWEEN %s AND %s GROUP BY 1,2,3,4""",
        (tenant, debut, fin),
    )
    return {(x["jour"], x["type"], x["frais"], x["mode"]): (x["nombre"], x["montant"]) for x in lignes}
