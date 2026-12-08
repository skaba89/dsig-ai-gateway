"""Les migrations forment une chaîne unique (une seule tête Alembic).

Des lots parallèles (V12, V13) peuvent créer deux révisions sur le même
parent : `alembic upgrade head` échoue alors. Ce test le détecte sans base.
"""
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

APP = Path(__file__).resolve().parents[2] / "app"


def test_single_head_and_linear_chain():
    cfg = Config(str(APP / "alembic.ini"))
    cfg.set_main_option("script_location", str(APP / "migrations"))
    scripts = ScriptDirectory.from_config(cfg)
    assert scripts.get_heads() == ["0004_retention"]
    chain = [r.revision for r in scripts.walk_revisions("base", "heads")]
    assert chain == ["0004_retention", "0003_usage_history", "0002_rag_support", "0001_initial"]
