import subprocess
from pathlib import Path
from unittest.mock import Mock


def test_v76_model_validation_offline(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "DSIG_FINAL99_V7_6.sh"
    subprocess.run(["bash", str(script), "--self-test"], check=True, cwd=tmp_path, timeout=15)
    assert not list(tmp_path.iterdir())


def test_v76_readonly_model_store(monkeypatch):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    launcher = (scripts / "dsig_phase8b_qualification_v7.sh").read_text()
    assert "docker volume" not in launcher
    assert "target=/candidate-models,readonly,bind-recursive=disabled" in launcher
    assert 'V76_CANDIDATE_STORE="$RUNTIME/model-copy" gate' in launcher
    monkeypatch.syspath_prepend(str(scripts))
    import phase8b_performance_gate as gate

    source = "/opt/dsig-perf-demo/reports/phase8b-v7-demo/work/runtime-A12z56/model-copy"
    state = {"Type": "tmpfs", "Destination": "/root/.ollama", "RW": True}
    data = {"Type": "bind", "Destination": "/candidate-models", "RW": False, "Source": source}
    store = Mock()
    store.is_dir.return_value = True
    store.resolve.return_value = store
    store.parent.stat.return_value.st_uid = 0
    store.parent.stat.return_value.st_mode = 0o700
    monkeypatch.setattr(gate, "Path", lambda _: store)
    check = gate.candidate_store_isolated
    assert check([state, data], source)
    assert not check([state, dict(data, RW=True)], source)
    assert not check([state, data, data], source)
    assert not check([state, dict(data, Source="/production")], source)
    assert not check([state, dict(data, Source="/production")], "/production")
    assert not check([dict(state, Type="volume"), data], source)
    store.parent.stat.return_value.st_mode = 0o755
    assert not check([state, data], source)
