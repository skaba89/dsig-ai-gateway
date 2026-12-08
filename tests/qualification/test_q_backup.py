"""Q05 - retention GFS et sauvegarde chiffree -> restauration (bout en bout, GPG ephemere)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import backup_tools as bt
import pytest

QDIR = Path(__file__).resolve().parents[2] / "scripts" / "qualification"


def test_gfs_keep() -> None:
    start = datetime(2026, 1, 1, 2, tzinfo=UTC)
    stamps = [start + timedelta(days=i) for i in range(120)]
    keep = bt.gfs_keep(stamps, daily=7, weekly=4, monthly=6)
    newest = max(stamps)
    assert newest in keep
    assert all(newest - timedelta(days=i) in keep for i in range(7))
    assert len(keep) <= 7 + 4 + 6
    assert len({(d.year, d.month) for d in keep}) >= 4


def test_retention_deletes_only_matching_files(tmp_path: Path) -> None:
    for i in range(10):
        stem = (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=i)).strftime("dsig-ai-%Y%m%dT%H%M%SZ")
        for ext in (".tar.gpg", ".tar.gpg.sha256", ".manifest.json"):
            (tmp_path / (stem + ext)).write_text("x")
    (tmp_path / "autre-fichier.tar.gpg").write_text("ne pas toucher")
    bt.main(["retention", str(tmp_path), "--daily", "3", "--weekly", "0", "--monthly", "0", "--delete"])
    assert len(list(tmp_path.glob("dsig-ai-*.tar.gpg"))) == 3
    assert len(list(tmp_path.glob("*.manifest.json"))) == 3
    assert (tmp_path / "autre-fichier.tar.gpg").exists()


def _gpg_env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    env = {**os.environ, "GNUPGHOME": str(home)}
    subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "", "--quick-gen-key", "qualif-test@example.invalid",
                    "ed25519", "default", "1d"], env=env, check=True, capture_output=True)
    subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "", "--quick-add-key",
                    _fpr(env), "cv25519", "encr", "1d"], env=env, check=True, capture_output=True)
    return env


def _fpr(env: dict[str, str]) -> str:
    out = subprocess.run(["gpg", "--batch", "--with-colons", "--list-keys"], env=env, check=True,
                         capture_output=True, text=True).stdout
    return next(line.split(":")[9] for line in out.splitlines() if line.startswith("fpr"))


@pytest.mark.skipif(not shutil.which("gpg"), reason="gpg absent")
def test_backup_restore_roundtrip_and_tamper_detection(tmp_path: Path) -> None:
    src = tmp_path / "install"
    (src / "secrets").mkdir(parents=True)
    (src / "compose.yaml").write_text("name: test\nservices: {}\n")
    keys = src / "secrets" / "keys.json"
    keys.write_text('{"app": "' + "k" * 40 + '"}')
    keys.chmod(0o600)
    env = {**_gpg_env(tmp_path), "SOURCE_DIR": str(src), "BACKUP_ROOT": str(tmp_path / "bk"),
           "EVIDENCE_DIR": str(tmp_path / "ev"), "WITH_DB": "0", "MODELS_INVENTORY": "0", "SKIP_DOCKER": "1",
           "TMPDIR": str(tmp_path)}
    env["BACKUP_GPG_RECIPIENT"] = _fpr(env)
    res = subprocess.run(["bash", str(QDIR / "q05-backup.sh")], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    archive = Path(res.stdout.strip().splitlines()[-1])
    assert archive.exists() and archive.suffix == ".gpg"
    assert b"kkkkkkkk" not in archive.read_bytes(), "secret en clair dans l'archive"
    assert oct(archive.stat().st_mode)[-3:] == "600"

    res = subprocess.run(["bash", str(QDIR / "q05-restore-test.sh"), str(archive)], env=env,
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    report = json.loads(next((tmp_path / "ev").glob("restore-*.json")).read_text())
    assert report["pass"] and report["checks"]["internal_sha256"] and report["checks"]["secrets_0600"]
    assert report["rto_measured_s"] >= 0

    with archive.open("r+b") as f:  # alteration d'un octet
        f.seek(40)
        b = f.read(1)
        f.seek(40)
        f.write(bytes([b[0] ^ 0xFF]))
    res = subprocess.run(["bash", str(QDIR / "q05-restore-test.sh"), str(archive)], env=env,
                         capture_output=True, text=True)
    assert res.returncode != 0 and "empreinte" in res.stderr


def test_backup_refuses_without_recipient(tmp_path: Path) -> None:
    env = {**os.environ, "SOURCE_DIR": str(tmp_path), "BACKUP_ROOT": str(tmp_path / "bk")}
    env.pop("BACKUP_GPG_RECIPIENT", None)
    res = subprocess.run(["bash", str(QDIR / "q05-backup.sh")], env=env, capture_output=True, text=True)
    assert res.returncode != 0 and "BACKUP_GPG_RECIPIENT" in res.stderr
    assert not list((tmp_path / "bk").glob("*.tar*")) if (tmp_path / "bk").exists() else True
