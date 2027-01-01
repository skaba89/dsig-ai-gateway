import os
import sys
from pathlib import Path

import psycopg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gsp  # noqa: E402
import recepteur  # noqa: E402

ADMIN = os.environ.get("E03_ADMIN_URL", "")
COTES = {"gsp": gsp.SCHEMA, "kora": recepteur.SCHEMA}


def adresse(role, base):
    return psycopg.conninfo.make_conninfo(ADMIN, user=f"{role}_e03", password=f"fictif-{role}", dbname=f"{base}_e03")


@pytest.fixture
def bases():
    """Deux bases neuves par test, chacune avec son rôle sans privilège. Jamais sautées : la CI doit les avoir."""
    assert ADMIN, "E03_ADMIN_URL absent"
    assert "localhost" in ADMIN, "base jetable locale à la CI exigée"
    with psycopg.connect(ADMIN, autocommit=True) as admin:
        for cote in COTES:
            admin.execute(f"DROP DATABASE IF EXISTS {cote}_e03 WITH (FORCE)")
            admin.execute(f"DROP ROLE IF EXISTS {cote}_e03")
            admin.execute(f"CREATE ROLE {cote}_e03 LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'fictif-{cote}'")
            admin.execute(f"CREATE DATABASE {cote}_e03 OWNER {cote}_e03")
            admin.execute(f"REVOKE CONNECT ON DATABASE {cote}_e03 FROM PUBLIC")
    connexions = {c: psycopg.connect(adresse(c, c), autocommit=True) for c in COTES}
    for cote, schema in COTES.items():
        connexions[cote].execute(schema)
    yield connexions
    for connexion in connexions.values():
        connexion.close()
