"""Q03 - logique du garde-fou (fonction pure) et perimetre d'action."""
from __future__ import annotations

from dataclasses import asdict

import pytest
import qlib
import vps_guard as g


def metrics(**kw) -> g.Metrics:
    base = dict(mem_available_mib=6000, psi_some_avg10=0.0, psi_full_avg10=0.0, cpu_busy_pct=20.0,
                disks=[{"path": "/", "total_gib": 96, "free_gib": 45, "used_pct": 53}], oom_kills=6,
                containers=[{"name": "kora-api-1", "state": "running", "health": "healthy", "restarts": 0,
                             "is_ai": False},
                            {"name": "dsig-ai-gateway-ollama-1", "state": "running", "health": "none",
                             "restarts": 0, "is_ai": True}])
    base.update(kw)
    return g.Metrics(**base)


T = g.Thresholds(reserve_mib=3072, warn_mib=3584)


def test_ok() -> None:
    assert g.level(g.evaluate(metrics(), T)) == 0


@pytest.mark.parametrize(("avail", "lvl"), [(3071, 2), (3072, 1), (3583, 1), (3584, 0)])
def test_reserve_3gib(avail: int, lvl: int) -> None:
    assert g.level(g.evaluate(metrics(mem_available_mib=avail), T)) == lvl


def test_psi_full_is_critical() -> None:
    assert g.level(g.evaluate(metrics(psi_full_avg10=6.0), T)) == 2
    assert g.level(g.evaluate(metrics(psi_some_avg10=12.0), T)) == 1


def test_disk() -> None:
    m = metrics(disks=[{"path": "/", "total_gib": 96, "free_gib": 4.0, "used_pct": 95.8}])
    assert g.level(g.evaluate(m, T)) == 2


def test_new_oom_and_app_degradation_vs_baseline() -> None:
    base = asdict(metrics())
    assert g.level(g.evaluate(metrics(oom_kills=7), T, base)) == 2
    sick = metrics()
    sick.containers[0] = {**sick.containers[0], "health": "unhealthy"}
    assert g.level(g.evaluate(sick, T, base)) == 2
    restarted = metrics()
    restarted.containers[0] = {**restarted.containers[0], "restarts": 1}
    assert g.level(g.evaluate(restarted, T, base)) == 2


def test_ai_container_changes_are_not_app_regressions() -> None:
    base = asdict(metrics())
    m = metrics()
    m.containers[1] = {**m.containers[1], "state": "exited"}
    assert g.level(g.evaluate(m, T, base)) == 0


def _c(name: str, project: str, service: str, state: str = "running") -> qlib.Container:
    return qlib.Container(id=name, name=name, project=project, service=service, state=state, health="none",
                          restarts=0, image="x")


def test_targets_only_heavy_ai_services() -> None:
    cs = [_c("kora-api-1", "kora", "api"), _c("ollama-x", "dsig-ai-gateway", "ollama"),
          _c("gw", "dsig-ai-gateway", "gateway"), _c("w", "dsig-ai-gateway", "worker"),
          _c("stopped", "dsig-ai-gateway", "ollama", "exited"), _c("fake", "dsig-ai-gateway-x", "ollama")]
    assert {c.name for c in g.ai_targets(cs)} == {"ollama-x", "w"}
    assert {c.name for c in g.ai_targets(cs, all_services=True)} == {"ollama-x", "gw", "w"}


def test_protect_never_stops_foreign_containers(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped: list[str] = []
    cs = [_c("kora-api-1", "kora", "api"), _c("ollama-x", "dsig-ai-gateway", "ollama")]
    monkeypatch.setattr(qlib, "list_containers", lambda: cs)
    monkeypatch.setattr(qlib, "discover_ollama_url", lambda _u=None: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setattr(qlib, "docker", lambda *a, **k: stopped.append(a[-1]) or "")
    out = g.protect("test")
    assert stopped == ["ollama-x"] and out["stopped"] == ["ollama-x"]


def test_cpu_crit_can_be_disabled_for_permanent_timer(monkeypatch: pytest.MonkeyPatch) -> None:
    t = g.Thresholds(cpu_crit_pct=101.0)
    assert g.level(g.evaluate(metrics(cpu_busy_pct=100.0), t)) == 1


def test_ignored_containers_are_explicit_only() -> None:
    rec = {"name": "gsp-rec-api-1", "state": "running", "health": "healthy", "restarts": 0, "is_ai": False}
    before, after = metrics(), metrics()
    before.containers.append(rec)
    after.containers.append({**rec, "state": "exited"})
    base = asdict(before)
    assert g.level(g.evaluate(after, g.Thresholds(ignore_containers=""), base)) == 2
    ign = g.Thresholds(ignore_containers=r"^gsp-(q|rec)-")
    assert g.level(g.evaluate(after, ign, base)) == 0
    after.containers[0] = {**after.containers[0], "state": "exited"}  # kora reste surveille
    assert g.level(g.evaluate(after, ign, base)) == 2


def test_cpu_spike_is_debounced_but_memory_is_not() -> None:
    hot = g.evaluate(metrics(cpu_busy_pct=99.0), T)
    streak, levels = 0, []
    for _ in range(3):
        fs, streak = g.debounce_cpu(hot, streak, 3)
        levels.append(g.level(fs))
    assert levels == [1, 1, 2]
    assert g.debounce_cpu(g.evaluate(metrics(), T), streak, 3)[1] == 0
    both = g.evaluate(metrics(cpu_busy_pct=99.0, mem_available_mib=3000), T)
    assert g.level(g.debounce_cpu(both, 0, 3)[0]) == 2


def test_list_containers_survives_vanished_container(monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    row = {"Id": "a1", "Name": "/kora-api-1", "Config": {"Labels": None}, "State": {"Status": "running"},
           "HostConfig": {}}

    def fake(*args: str, check: bool = True, **_: object) -> str:
        if args[0] == "ps":
            return "a1\nb2\n"
        assert check is False  # inspect sort en erreur si b2 a disparu
        return json.dumps([row])

    monkeypatch.setattr(qlib, "docker", fake)
    assert [c.name for c in qlib.list_containers()] == ["kora-api-1"]
