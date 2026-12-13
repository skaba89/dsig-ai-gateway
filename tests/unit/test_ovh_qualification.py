"""V11-A : budget mémoire, synthèse des mesures, garde-fou mémoire.

Les valeurs d'hôte utilisées ici reproduisent le VPS décrit par DSIG
(11,4 Gio, ~5,6 Gio disponibles). Elles testent la LOGIQUE, pas le VPS.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import measure  # noqa: E402
import membudget  # noqa: E402
import qualify  # noqa: E402

GIB = 1024 * 1024  # kB par Gio


def meminfo(total_gib: float, avail_gib: float) -> dict[str, int]:
    return {"MemTotal": int(total_gib * GIB), "MemAvailable": int(avail_gib * GIB)}


def ultra_lite():
    return membudget.limits_from_compose({}, "ultra-lite")


def test_units():
    assert membudget.to_mib("3g") == 3072
    assert membudget.to_mib("512m") == 512
    assert membudget.to_mib("3221225472") == 3072
    assert membudget.to_mib(805306368) == 768
    with pytest.raises(membudget.BudgetError):
        membudget.to_mib("beaucoup")


def test_ultra_lite_default_limits_are_no_go_on_current_vps():
    r = membudget.compute(meminfo(11.4, 5.6), ultra_lite())
    # 4096 + 512 (limites) + 2 × 64 (surcoût) + max(3072, 10 % de 11673) = 7808 Mio
    assert (r["ai_budget_mib"], r["overhead_mib"], r["reserve_mib"]) == (4608, 128, 3072)
    assert r["required_mib"] == 7808 and r["verdict"] == "NO-GO"


def test_ultra_lite_with_ollama_2g_needs_5760_available():
    # OLLAMA_MEM_LIMIT=2g : 2048 + 512 + 128 + 3072 = 5760 Mio. GO à 5,9 Gio
    # (repos mesuré par l'audit Q01), NO-GO à 5,6 Gio : la mesure tranche.
    limits = membudget.limits_from_compose({"services": {"ollama": {"mem_limit": "2g"}}}, "ultra-lite")
    assert membudget.compute(meminfo(11.4, 5.9), limits)["margin_mib"] == 6041 - 5760
    assert membudget.compute(meminfo(11.4, 5.6), limits)["verdict"] == "NO-GO"


def test_enterprise_on_current_vps_is_no_go():
    r = membudget.compute(meminfo(11.4, 5.6), membudget.limits_from_compose({}, "enterprise"))
    assert r["verdict"] == "NO-GO" and r["required_mib"] > 5734


def test_compose_limits_override_defaults():
    cfg = {"services": {"ollama": {"mem_limit": "4294967296"}, "gateway": {"mem_limit": "512m"}}}
    assert membudget.limits_from_compose(cfg, "ultra-lite") == {"ollama": 4096, "gateway": 512}


def test_running_ai_services_are_given_back_before_comparison():
    # Les services IA tournent déjà et consomment leur limite (4 Gio) : un
    # redémarrage n'est pas refusé à cause de leur propre consommation.
    tight = meminfo(11.4, 5.0)
    assert membudget.compute(tight, ultra_lite())["verdict"] == "NO-GO"
    assert membudget.compute(tight, ultra_lite(), running_mib=4096)["verdict"] == "GO"


def test_thresholds_can_be_raised_never_lowered(monkeypatch):
    monkeypatch.setenv("DSIG_RESERVE_MIN_MIB", "4096")
    assert membudget.compute(meminfo(11.4, 5.6), ultra_lite())["reserve_mib"] == 4096
    monkeypatch.setenv("DSIG_RESERVE_MIN_MIB", "2048")  # ancien plancher : refusé
    with pytest.raises(membudget.BudgetError):
        membudget.compute(meminfo(11.4, 5.6), ultra_lite())
    monkeypatch.delenv("DSIG_RESERVE_MIN_MIB")
    monkeypatch.setenv("DSIG_RESERVE_PCT", "0.01")
    with pytest.raises(membudget.BudgetError):
        membudget.compute(meminfo(11.4, 5.6), ultra_lite())


def test_cli_exit_codes(tmp_path):
    p = tmp_path / "meminfo"
    # 8 Gio disponibles couvrent l'Ultra-Lite qwen3:4b-q4_K_M (7 808 Mio) et restent
    # sous le besoin Enterprise.
    p.write_text(f"MemTotal: {int(11.4 * GIB)} kB\nMemAvailable: {int(8.0 * GIB)} kB\n")
    assert membudget.main(["--meminfo", str(p)]) == 0
    assert membudget.main(["--meminfo", str(p), "--profile", "enterprise"]) == 1
    p.write_text("rien\n")
    assert membudget.main(["--meminfo", str(p)]) == 2


def test_mem_usage_parsing():
    assert measure.mem_usage_mib("1.5GiB / 3GiB") == 1536
    assert measure.mem_usage_mib("512MiB / 3GiB") == 512
    assert round(measure.mem_usage_mib("2048KiB / 1GiB"), 1) == 2.0


PASSING = {"verdict": "PASS", "cases": 9, "passed": 9, "latency_s": {"median": 3.1}}


def test_inference_summary_pass_and_peaks():
    s = measure.summarize_inference(
        ["dsig-ai-gateway-ollama-1 900MiB / 3GiB", "dsig-ai-gateway-ollama-1 1.2GiB / 3GiB"],
        [5_000_000, 4_200_000], {"o": {"oom": False, "restarts": 0}},
        {"o": {"oom": False, "restarts": 0}}, PASSING, reserve_mib=1167)
    assert s["verdict"] == "PASS"
    assert s["peak_mem_mib"] == {"dsig-ai-gateway-ollama-1": 1228.8}
    assert s["min_mem_available_mib"] == 4101


def test_autonomous_capabilities_preserve_all_qualification_cases():
    cases = [case[0] for case in qualify.CASES]
    grouped = [case for group in qualify.CASES_BY_CAPABILITY.values() for case in group]
    assert sorted(grouped) == sorted(cases)
    sample = [{"case": case, "ok": case != "capitale"} for case in cases for _ in range(2)]
    capabilities = qualify.capability_results(sample)
    assert sum(result["cases"] for result in capabilities.values()) == 16
    assert sum(result["passed"] for result in capabilities.values()) == 14
    assert capabilities["connaissance_factuelle_autonome"] == {"cases": 4, "passed": 2, "verdict": "PARTIAL"}
    assert capabilities["redaction_assistee"] == {"cases": 0, "passed": 0, "verdict": "NOT_MEASURED"}


@pytest.mark.parametrize("after,mem,qualify,expected", [
    ({"o": {"oom": True, "restarts": 0}}, [5_000_000], PASSING, "OOMKilled"),
    ({"o": {"oom": False, "restarts": 1}}, [5_000_000], PASSING, "redémarré"),
    ({"o": {"oom": False, "restarts": 0}}, [900_000], PASSING, "réserve"),
    ({"o": {"oom": False, "restarts": 0}}, [5_000_000], {"verdict": "PARTIAL"}, "PARTIAL"),
    ({"o": {"oom": False, "restarts": 0}}, [5_000_000], None, "absente"),
])
def test_inference_summary_failures(after, mem, qualify, expected):
    s = measure.summarize_inference([], mem, {"o": {"oom": False, "restarts": 0}}, after, qualify,
                                    reserve_mib=1167)
    assert s["verdict"] == "FAIL" and any(expected in p for p in s["problems"])


def test_saas_diff():
    before = {"endpoints": {"kora": {"code": 200, "seconds": 0.2}, "gt": {"code": 200, "seconds": 0.3}},
              "containers": {"kora-api": {"running": True, "restarts": 0, "oom": False}}}
    same = json.loads(json.dumps(before))
    assert measure.saas_diff(before, same)["verdict"] == "PASS"
    down = json.loads(json.dumps(before))
    down["endpoints"]["kora"]["code"] = 502
    assert "kora: HTTP 200 -> 502" in measure.saas_diff(before, down)["problems"]
    slow = json.loads(json.dumps(before))
    slow["endpoints"]["gt"]["seconds"] = 2.5
    d = measure.saas_diff(before, slow)
    assert d["verdict"] == "PASS" and d["warnings"]
    restarted = json.loads(json.dumps(before))
    restarted["containers"]["kora-api"]["restarts"] = 1
    assert measure.saas_diff(before, restarted)["verdict"] == "FAIL"
    oom = json.loads(json.dumps(before))
    oom["containers"]["kora-api"].update(running=False, oom=True)
    assert len(measure.saas_diff(before, oom)["problems"]) == 2


# --- garde-fou : exécuté avec un faux "docker" qui consigne ses arguments ---

needs_bash = pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None,
                                reason="script bash exécuté sous Linux (CI)")


def test_runner_rehearsal_installs_and_requires_primary_model():
    workflow = (ROOT / ".github/workflows/ovh-rehearsal.yml").read_text(encoding="utf-8")
    assert "AI_MODEL=qwen3:4b-q4_K_M" in workflow
    assert "AI_ALLOWED_MODELS=qwen3:4b-q4_K_M" in workflow
    assert 'QUALIFY_MODELS: "qwen3:4b-q4_K_M"' in workflow
    assert 'expected = "qwen3:4b-q4_K_M"' in workflow
    assert 'inf["functional"][expected]["verdict"] == "PASS"' in workflow


@pytest.fixture
def watchdog_env(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    calls = tmp_path / "docker.calls"
    fake = bindir / "docker"
    # "compose ps --services" annonce ollama en cours ; tout appel est consigné.
    fake.write_text(f"""#!/usr/bin/env bash
echo "$*" >> {calls}
if [[ "$*" == *"ps --status running --services"* ]]; then echo ollama; fi
""")
    fake.chmod(0o755)
    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", STATE_DIR=str(tmp_path / "state"),
               MEMINFO_FILE=str(tmp_path / "meminfo"), PSI_FILE=str(tmp_path / "psi"))
    return env, tmp_path, calls


def _sample(env, tmp_path, avail_gib, psi_full=0.0):
    (tmp_path / "meminfo").write_text(
        f"MemTotal: {int(11.4 * GIB)} kB\nMemAvailable: {int(avail_gib * GIB)} kB\n")
    (tmp_path / "psi").write_text(
        f"some avg10=0.00 avg60=0.00 avg300=0.00 total=0\nfull avg10={psi_full:.2f} avg60=0.00 avg300=0.00 total=0\n")
    return subprocess.run(["bash", str(ROOT / "scripts/21-ai-watchdog.sh"), "--once"], env=env,
                          capture_output=True, text=True, timeout=30)


def _stops(calls: Path) -> list[str]:
    return [line for line in calls.read_text().splitlines() if " stop " in f" {line} "] \
        if calls.exists() else []


@needs_bash
def test_watchdog_stops_only_ai_services_after_consecutive_breaches(watchdog_env):
    env, tmp, calls = watchdog_env
    assert _sample(env, tmp, 5.0).returncode == 0
    assert _sample(env, tmp, 0.8).returncode == 0      # 1re alerte : pas encore d'arrêt
    assert _stops(calls) == []
    r = _sample(env, tmp, 0.8)                          # 2e alerte consécutive : arrêt
    assert r.returncode == 3, r.stderr
    stops = _stops(calls)
    assert len(stops) == 1 and stops[0].endswith("stop ollama")
    assert "-p dsig-ai-gateway" in stops[0]              # jamais un autre projet
    event = json.loads((tmp / "state/watchdog.log").read_text().splitlines()[-1])
    assert event["stopped"] == "ollama" and "reserve" in event["reason"]


@needs_bash
def test_watchdog_recovery_resets_counter_and_psi_triggers(watchdog_env):
    env, tmp, calls = watchdog_env
    _sample(env, tmp, 0.8)
    _sample(env, tmp, 5.0)                               # retour à la normale : compteur remis à 0
    assert _sample(env, tmp, 0.8).returncode == 0 and _stops(calls) == []
    _sample(env, tmp, 5.0)                               # remise à 0 avant le cas PSI
    assert _sample(env, tmp, 5.0, psi_full=25).returncode == 0
    assert _sample(env, tmp, 5.0, psi_full=25).returncode == 3


@needs_bash
def test_watchdog_dry_run_never_stops(watchdog_env):
    env, tmp, calls = watchdog_env
    env["DRY_RUN"] = "1"
    _sample(env, tmp, 0.5)
    _sample(env, tmp, 0.5)
    assert _stops(calls) == []
    assert json.loads((tmp / "state/watchdog.log").read_text())["dry_run"] == 1
