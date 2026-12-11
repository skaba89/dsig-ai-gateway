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
    assert scripts.get_heads() == ["0009_qwen3_4b"]
    chain = [r.revision for r in scripts.walk_revisions("base", "heads")]
    assert chain == [
        "0009_qwen3_4b", "0008_quality_dossiers", "0007_workflow_audit", "0006_rag_hybrid", "0005_audit_trail",
        "0004_retention", "0003_usage_history", "0002_rag_support", "0001_initial",
    ]


def test_0005_downgrade_really_removes_the_audit_writes():
    import importlib.util

    path = Path(__file__).resolve().parents[2] / "app/migrations/versions/0005_audit_trail.py"
    spec = importlib.util.spec_from_file_location("m0005", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    executed = []
    mod.op = type("Op", (), {"execute": staticmethod(executed.append)})
    mod.downgrade()
    assert len(executed) == 2 and all("audit_log" not in sql for sql in executed)
    assert "DELETE FROM documents" in executed[0] and "DELETE FROM documents" in executed[1]


def test_0007_retention_floor_literal_matches_min_days():
    import importlib.util
    import re

    path = Path(__file__).resolve().parents[2] / "app/migrations/versions/0007_workflow_audit.py"
    spec = importlib.util.spec_from_file_location("m0007", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    floors = re.findall(r"d::int >= (\d+)", mod._IMMUTABLE_V2) + re.findall(r"p_days < (\d+)", mod._PURGE) \
        + re.findall(r"min\. (\d+) jours", mod._PURGE)
    assert floors == [str(mod.MIN_DAYS)] * 3
