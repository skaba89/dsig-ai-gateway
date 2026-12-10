#!/usr/bin/env bash
# Qualification V11 sur le VPS OVH, de bout en bout, arrêt au premier NO-GO.
#
#   Étape 1 (toujours, lecture seule) : audit, instantané SaaS, budget mémoire.
#   Étape 2 (seulement avec CONFIRM_OVH=yes) : sauvegarde, installation
#     Ultra-Lite, modèle, passerelle, inférence mesurée, sécurité HTTP,
#     non-régression SaaS.
#
# Interdits respectés : pas de nettoyage Docker, pas de suppression de volume,
# pas d'action sur les autres projets, pas de modification de Caddy/DNS/pare-feu.
# Profil Enterprise refusé ici (non dimensionné sur le VPS actuel).
#
# Usage : bash scripts/24-ovh-qualification.sh                  # lecture seule
#         CONFIRM_OVH=yes QUALIFICATION_KEY=... bash scripts/24-ovh-qualification.sh
# Avec QUALIFICATION_EXISTING_RELEASE=yes, qualifie l'image publiée déjà en recette sans la reconstruire.
. "$(dirname "$0")/lib.sh"
[[ "$PROFILE" == ultra-lite ]] || die "qualification OVH : profil ultra-lite uniquement"
ts=$(date -u +%Y%m%dT%H%M%SZ)
report="state/ovh-qualification-$ts.json"
mkdir -p state
mode=audit
execution=target
[[ "${GITHUB_ACTIONS:-}" != true ]] || execution=ci
commit=$(git rev-parse --verify HEAD 2>/dev/null || true)
gateway_image=
if [[ "${CONFIRM_OVH:-}" == yes ]]; then
  mode=build
  [[ "${QUALIFICATION_EXISTING_RELEASE:-}" != yes ]] || mode=release
fi
declare -A step
record() { step[$1]="$2"; log "$1 : $2"; }
finish() {
  python3 - "$report" "$1" "$mode" "$execution" "$commit" "$gateway_image" "$PROFILE" \
    "${!step[@]}" -- "${step[@]}" <<'EOF'
import json, sys
from scripts.release_gate import host_fingerprint

path, rc, mode, execution, commit, image, profile = sys.argv[1:8]
args = sys.argv[8:]
sep = args.index("--")
keys, vals = args[:sep], args[sep + 1:]
steps = dict(zip(keys, vals))
verdict = "GO" if rc == "0" and steps and all(v in ("PASS", "GO", "SKIPPED") for v in steps.values()) else "NO-GO"
report = {"verdict": verdict, "steps": steps, "mode": mode, "execution": execution,
          "commit": commit, "gateway_image": image, "profile": profile, "host": host_fingerprint()}
with open(path, "w", encoding="utf-8") as f:
    json.dump(report, f, indent=1)
print(json.dumps(report))
sys.exit(0 if verdict == "GO" else 1)
EOF
}
# Le code de sortie reflète le verdict : un NO-GO n'est jamais rendu en succès.
on_exit() {
  local rc=$?
  finish "$rc" || rc=1
  exit "$rc"
}
trap on_exit EXIT

if bash scripts/00-audit-vps.sh > "state/audit-$ts.txt" 2>&1; then record audit PASS
else record audit FAIL; fi
bash scripts/23-saas-regression.sh snapshot "before-$ts"
record saas_before PASS
if budget=$(bash scripts/20-memory-budget.sh); then record memory_budget GO
else record memory_budget NO-GO; echo "$budget"; die "budget mémoire insuffisant : $budget"; fi
echo "$budget" > "state/budget-$ts.json"

if [[ "${CONFIRM_OVH:-}" != yes ]]; then
  record install SKIPPED
  log "Lecture seule terminée. Pour installer : CONFIRM_OVH=yes (après autorisation DSIG)."
  exit 0
fi
[[ -n "${QUALIFICATION_KEY:-}" ]] || die "QUALIFICATION_KEY (clé de scope chat) requise"

# run_step <nom> <commande...> : PASS/FAIL consigné ; FATAL=1 arrête la suite.
run_step() {
  local name="$1"; shift
  if "$@"; then record "$name" PASS; return 0; fi
  record "$name" FAIL
  [[ "${FATAL:-0}" == 1 ]] && die "$name en échec"
  return 0
}

running_release() {
  local id image
  id=$(compose ps -q gateway) || return 1
  [[ "$id" =~ ^[0-9a-f]{12,64}$ ]] || return 1
  image=$(docker inspect --format '{{if .State.Running}}{{.Config.Image}}{{end}}' "$id") || return 1
  [[ "$image" =~ ^ghcr\.io/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$ ]] || return 1
  printf '%s %s\n' "$id" "$image"
}

if [[ "$mode" == release ]]; then
  tracked_status=$(git status --porcelain --untracked-files=no) || die "checkout du candidat illisible"
  [[ "$commit" =~ ^[0-9a-f]{40}$ && -z "$tracked_status" ]] || die "checkout du candidat absent ou modifié"
  release_before=$(running_release) || die "passerelle absente ou image publiée par empreinte requise"
fi
FATAL=1 run_step backup bash scripts/10-backup.sh
if [[ "$mode" == release ]]; then
  FATAL=1 run_step install curl -fsS -o /dev/null "http://127.0.0.1:${GATEWAY_PORT}/readyz"
else
  FATAL=1 run_step install bash -c 'bash scripts/02-infrastructure.sh && bash scripts/03-models.sh && bash scripts/04-gateway.sh'
fi
run_step watchdog env DRY_RUN=1 bash scripts/21-ai-watchdog.sh --once
run_step inference bash scripts/22-inference-measure.sh
run_step http_security bash scripts/05-security.sh
bash scripts/23-saas-regression.sh snapshot "after-$ts"
run_step saas_regression bash -c "bash scripts/23-saas-regression.sh compare before-$ts after-$ts > state/saas-diff-$ts.json"
if [[ "$mode" == release ]]; then
  release_after=$(running_release) || die "image en service non vérifiable après les contrôles"
  [[ "$release_after" == "$release_before" ]] || die "la passerelle a été remplacée pendant la qualification"
  gateway_image=${release_after#* }
  record release_image PASS
fi
cat "state/saas-diff-$ts.json"
