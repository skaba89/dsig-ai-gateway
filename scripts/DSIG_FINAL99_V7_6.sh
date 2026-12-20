#!/usr/bin/env bash
# Run from the approved clean checkout on Contabo. Repeat with the same SHA to resume.
set -euo pipefail
umask 077
cd "$(dirname "$(realpath "$0")")/.."
exec python3 -I - "$@" <<'PY'
import csv, fcntl, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

launcher = Path("scripts/dsig_phase8b_qualification_v7.sh")
required = ("static","integration","historical","independent","runtime","multimodel","gsp",
            "historical_50_exact_replay","enterprise_approval")

def summarize(rc, gates, same):
    # External SaaS acceptance and human approval remain outside the automatic checks.
    passed = rc == 0 and same and all(gates.get(k) in ("PASS","REUSED_PASS") for k in required)
    return dict(exit_code=rc, production_unchanged=same, gates=gates,
                technical="GO" if passed else "NO-GO", verdict="NO-GO",
                pending="Independent SaaS acceptance and signed release review")

if sys.argv[1:] == ["--self-test"]:
    subprocess.run(["bash","-n",launcher],check=True)
    gates = dict.fromkeys(required,"PASS")
    if summarize(0,gates,True)["technical"] != "GO": sys.exit(1)
    for rc, data, same in [(1,gates,True),(0,{},True),(0,gates,False),
                           (0,dict(gates,multimodel="NOT_EXECUTED"),True)]:
        if summarize(rc,data,same)["technical"] != "NO-GO": sys.exit(1)
    sys.exit(0)

if len(sys.argv)!=3 or sys.argv[1]!="--sha" or not re.fullmatch("[0-9a-f]{40}",sys.argv[2]):
    sys.exit("Usage: bash scripts/DSIG_FINAL99_V7_6.sh --sha FULL_MAIN_SHA")
sha=sys.argv[2]
if os.geteuid()!=0 or os.uname().nodename.split(".")[0]!="dsig-ai-node-01":
    sys.exit("Contabo qualification host required")
def git(*args):
    return subprocess.check_output(["git",*args],text=True,timeout=60).strip()
remote="https://github.com/skaba89/dsig-ai-gateway.git"
if git("rev-parse","HEAD")!=sha or git("status","--porcelain") or git(
        "ls-remote",remote,"refs/heads/main").split()[0]!=sha:
    sys.exit("Clean approved main required")
root=Path("/opt/dsig-perf-demo/reports")
out=root/("phase8b-v7-v76-"+sha)
out.mkdir(mode=0o700,parents=True,exist_ok=True)
if out.resolve()!=out or out.stat().st_uid or out.stat().st_mode & 0o077:
    sys.exit("Unsafe report directory")
lock=(out/".v76.lock").open("a")
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
live=out/"current"
start=time.time_ns()
cpu=len(os.sched_getaffinity(0))
mem=int(next(l.split()[1] for l in Path("/proc/meminfo").read_text().splitlines()
             if l.startswith("MemAvailable:")))
disk=shutil.disk_usage(out).free
def save(report):
    report.update(commit=sha,cpu=cpu,available_kib=mem,free_bytes=disk,started_ns=start)
    for suffix,data in [("json",json.dumps(report,indent=2)),
                        ("md","# FINAL99 V7.6 — "+report["verdict"]+"\n\n"+
                         "\n".join("- "+k+" "+json.dumps(v) for k,v in report.items()))]:
        temp=out/(".tmp."+suffix)
        temp.write_text(data+"\n")
        temp.replace(out/("FINAL99_V76."+suffix))
save(summarize(None,{},False))
print(out/"FINAL99_V76.md",flush=True)
if cpu<8 or mem<12*1024**2 or disk<2**30:
    sys.exit("Insufficient capacity")
rc=subprocess.run(["bash",launcher,"--sha",sha,"--stage","all","--report",out],
                  env=dict(os.environ,ALLOW_PULL="0")).returncode
def fresh(name):
    p=live/name
    return p.read_bytes() if p.is_file() and p.stat().st_mtime_ns>=start else b""
before=fresh("production-before.txt")
same=bool(before) and before==fresh("production-after.txt")
rows=csv.DictReader(fresh("gates.tsv").decode().splitlines(),delimiter="\t")
report=summarize(rc,{row["gate"]:row["status"] for row in rows},same)
save(report)
sys.exit(0 if report["verdict"]=="GO" else 1)
PY
