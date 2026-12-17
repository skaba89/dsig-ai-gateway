"""R03/R06/R29 - gate de capacite et plan de nettoyage (fonctions pures, sans Docker)."""

from __future__ import annotations

import ast
from pathlib import Path

import capacity_gate as cg
import cleanup_plan as cp
import pytest

GIB = cg.GIB
P = cg.Policy(
    watch_pct=70,
    alert_pct=75,
    critical_pct=85,
    block_pct=90,
    reserve_gib=20,
    floor_gib=5,
    margin_pct=10,
    extract_ratio=2.5,
)
SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "qualification"


def gate(used_gib: float, free_gib: float, total_gib: float = 100, **need: float) -> cg.Verdict:
    return cg.evaluate(int(total_gib * GIB), int(used_gib * GIB), int(free_gib * GIB), cg.Need(**need), P)


@pytest.mark.parametrize(("used", "level"), [(50, "NORMAL"), (72, "SURVEILLANCE"), (76, "ALERTE")])
def test_levels_without_deploy(used: float, level: str) -> None:
    assert gate(used, 100 - used, logs_mib=0).level == level


def test_critical_when_reserve_not_held() -> None:
    v = gate(83, 17, logs_mib=0)  # 83 % mais 17 Gio < reserve 20 Gio
    assert v.level == "CRITIQUE"
    assert any("reserve" in r for r in v.reasons)


def test_peak_not_current_free_space() -> None:
    # 74 % aujourd'hui, mais le pic (image + decompression + sauvegarde) depasse 75 %.
    v = gate(74, 26, pull_mib=1024, backup_mib=1024, logs_mib=0)
    assert v.used_pct < 75 <= v.projected_pct
    assert v.level == "ALERTE"


def test_extract_ratio_used_when_unknown() -> None:
    c = cg.Need(pull_mib=100, logs_mib=0).components(P)
    assert c["decompression"] == 250
    assert c["marge"] == pytest.approx(35)


def test_block_at_90_or_below_floor() -> None:
    assert gate(90, 10, logs_mib=0).level == "BLOQUE"
    assert gate(60, 6, total_gib=66, pull_mib=1024, logs_mib=0).level == "BLOQUE"  # libre au pic < 5 Gio


def test_reserve_capped_on_small_disk() -> None:
    assert cg.effective_reserve(50, P) == 10
    assert cg.effective_reserve(200, P) == 20


def test_exit_codes() -> None:
    assert [cg.EXIT[x] for x in cg.LEVELS] == [0, 0, 1, 2, 3]


# --- plan de nettoyage ----------------------------------------------------------------


def img(i: str, repo: str, tag: str, created: str, uniq: str = "100MB") -> dict:
    return {"ID": i, "Repository": repo, "Tag": tag, "CreatedAt": created, "UniqueSize": uniq}


SNAP = {
    "system_df": {
        "Images": [
            img("sha256:run", "app-api", "v3", "2026-12-17"),
            img("sha256:n1", "app-api", "v2", "2026-12-16"),
            img("sha256:n2", "app-api", "v1", "2026-12-10"),
            img("sha256:rb", "app-api", "rollback-abc", "2026-12-01"),
            img("sha256:stop", "tool", "latest", "2026-12-01"),
            img("sha256:base", "python", "3.12-slim", "2026-11-01", "50MB"),
            img("sha256:base", "python", "3.12", "2026-11-01", "50MB"),
        ],
        "Volumes": [
            {"Name": "app_pg_data", "Size": "1GB", "Labels": ""},
            {"Name": "f00d", "Size": "500MB", "Labels": "com.docker.volume.anonymous="},
            {"Name": "misc", "Size": "1MB", "Labels": ""},
            {"Name": "live", "Size": "2GB", "Labels": ""},
        ],
        "BuildCache": [
            {"InUse": "false", "Shared": "false", "Size": "300MB"},
            {"InUse": "false", "Shared": "true", "Size": "1GB"},
        ],
    },
    "containers": [
        {"id": "c1", "name": "app-api-1", "image_id": "sha256:run", "running": True, "volumes": ["live"]},
        {"id": "c2", "name": "tool-1", "image_id": "sha256:stop", "running": False, "volumes": []},
    ],
}


def by_id(items: list[cp.Item]) -> dict[str, cp.Item]:
    return {f"{i.kind}:{i.name}": i for i in items}


def test_classification() -> None:
    items = by_id(cp.classify(SNAP, keep=1))
    assert items["image:app-api:v3"].category == "CONSERVER"
    assert items["image:app-api:v2"].category == "CONSERVER"  # N-1
    assert items["image:app-api:v1"].category == "CANDIDAT"
    assert items["image:app-api:rollback-abc"].category == "INTERDIT"
    assert items["image:tool:latest"].category == "INCONNU"
    assert items["volume:app_pg_data"].category == "INTERDIT"
    assert items["volume:f00d"].category == "INTERDIT"  # anonyme : peut contenir PostgreSQL
    assert items["volume:misc"].category == "INCONNU"
    assert items["volume:live"].category == "CONSERVER"
    assert items["cache:2 entrees (2 inactives)"].category == "EXTERNALISER"


def test_duplicate_tags_counted_once() -> None:
    s = cp.summary(cp.classify(SNAP, keep=1))
    assert s["CANDIDAT"]["octets"] == 100_000_000 + 50_000_000


def test_keep_zero_and_two() -> None:
    assert by_id(cp.classify(SNAP, keep=0))["image:app-api:v2"].category == "CANDIDAT"
    assert by_id(cp.classify(SNAP, keep=2))["image:app-api:v1"].category == "CONSERVER"


def test_no_volume_ever_candidate_and_commands_are_commented() -> None:
    items = cp.classify(SNAP, keep=0)
    assert all(i.category != "CANDIDAT" for i in items if i.kind == "volume")
    assert all(i.command.startswith("# docker image rm ") for i in items if i.command)
    md = cp.to_markdown(items)
    assert "SIMULATION" in md


@pytest.mark.parametrize("name", ["cleanup_plan.py", "capacity_gate.py"])
def test_never_destructive(name: str) -> None:
    """Aucun appel destructeur dans le code execute (les commandes proposees sont du texte commente)."""
    tree = ast.parse((SCRIPTS / name).read_text())
    calls = [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.Call)]
    for forbidden in ("prune", "'rm'", '"rm"', "'down'", '"down"', "history", "rmi"):
        assert not any(forbidden in c for c in calls), forbidden


def test_shell_audit_is_read_only() -> None:
    sh = (SCRIPTS / "disk_audit.sh").read_text()
    code = "\n".join(line for line in sh.splitlines() if not line.lstrip().startswith("#"))
    for forbidden in ("prune", " rm ", "rmi", "down -v", "buildx history", "docker exec", "printenv", ".env"):
        assert forbidden not in code, forbidden
    ps1 = (SCRIPTS / "disk_audit.ps1").read_text()
    for forbidden in ("Remove-Item", "prune", "Clear-", "Optimize-VHD", "buildx history"):
        assert forbidden not in ps1, forbidden
