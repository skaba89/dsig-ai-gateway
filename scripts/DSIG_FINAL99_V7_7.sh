#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd "$(dirname "$(realpath "$0")")/.."
v7=scripts/dsig_phase8b_qualification_v7.sh
root=/opt/dsig-perf-demo/reports
case ${1:-} in
  --self-test)
    bash -n "$v7"
    bash -n scripts/v77_restore.sh
    bash scripts/DSIG_FINAL99_V7_6.sh --self-test
    exec python3 -I scripts/v77_report.py --self-test ;;
  --audit)
    git rev-parse HEAD
    hostname -s
    nproc
    grep -E 'MemAvailable|SwapFree' /proc/meminfo
    df -Pk .
    exit ;;
  --preflight|--run) mode=$1; shift ;;
  *) echo "Use --audit | --self-test | --preflight SHA | --run SHA [stage] [resume-directory]"; exit 2 ;;
esac
export V77_MAX_CONCURRENCY=${V77_MAX_CONCURRENCY:-2}
[[ $V77_MAX_CONCURRENCY =~ ^[248]$ ]] || exit 2
sha=${1:-}
stage=${2:-all}
[[ $# -le 3 && $sha =~ ^[0-9a-f]{40}$ && $stage =~ ^(all|static|integration|historical|independent|runtime|multimodel|gsp)$ ]] || exit 2
# Check GSP only when requested. A completely absent optional setup stays NOT_EXECUTED.
if [[ $stage == all || $stage == gsp ]]; then
  missing=()
  configured=0
  for key in PROJECT FIXTURE SCHOOL_CONTAINER OFFLINE_CONTAINER GATEWAY_CONTAINER SCHOOL_URL OFFLINE_URL MODEL; do
    field="V7_GSP_$key"
    if [[ -n ${!field:-} ]]; then
      configured=1
    else
      missing+=("$field")
    fi
  done
  if (( ${#missing[@]} )) && [[ $configured == 1 || $stage == gsp ]]; then
    printf 'Missing isolated GSP settings: %s\n' "${missing[*]}" >&2
    exit 2
  fi
fi
[[ $EUID == 0 && $(hostname -s) == dsig-ai-node-01 && -S /var/run/docker.sock ]] || exit 2
[[ $(git rev-parse HEAD) == "$sha" ]]
dirty=$(git status --porcelain)
[[ -z $dirty ]]
remote=$(git ls-remote https://github.com/skaba89/dsig-ai-gateway.git refs/heads/main)
[[ ${remote%%[[:space:]]*} == "$sha" ]]
[[ -d $root && $(realpath "$root") == "$root" && $(stat -c %u "$root") == 0 ]]
[[ $(stat -c %a "$root") =~ ^7[05][05]$ ]]
[[ $(realpath .) != /opt/dsig-ai-gateway/source ]]
exec 8>"$root/.v77.lock"
flock -n 8
export ALLOW_PULL=0 V77_STRICT=1
if [[ $mode == --preflight ]]; then
  exec bash "$v7" --sha "$sha" --stage static --preflight-only
fi
if [[ $# == 3 ]]; then
  out=$3
  [[ $out =~ ^/opt/dsig-perf-demo/reports/phase8b-v7-v77-[a-zA-Z0-9]{8}$ && $(realpath "$out") == "$out" && $(stat -c %u:%a "$out") == 0:700 ]]
  [[ $(cat "$out/approved") == "$sha" ]]
else
  out=$(mktemp -d "$root/phase8b-v7-v77-XXXXXXXX")
  echo "$sha" > "$out/approved"
fi
attempt=$(mktemp -d "$out/run-XXXXXXXX")
echo "$attempt"
if [[ -d $out/current ]]; then mv "$out/current" "$attempt/previous"; fi
start=$(date +%s%N)
rc=0
publish_report() {
  python3 -I scripts/v77_report.py "$attempt" "$sha" "$start" "$1" "$stage"
}
interrupt_run() {
  trap '' INT TERM
  if [[ -n ${child:-} ]]; then
    kill -TERM "$child" 2>/dev/null || true
    wait "$child" || true
  fi
  publish_report "$1" || true
  exit "$1"
}
trap 'interrupt_run 130' INT
trap 'interrupt_run 143' TERM
bash "$v7" --sha "$sha" --stage "$stage" --report "$out" &
child=$!
wait "$child" || rc=$?
trap '' INT TERM
publish_report "$rc"
