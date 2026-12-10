#!/usr/bin/env bash
# Q01 - Audit independant, LECTURE SEULE (GitHub + VPS).
#   bash scripts/qualification/q01-audit.sh [> rapport.md]
# Necessite : gh authentifie (depot), docker (VPS). Aucune ecriture hors $EVIDENCE_DIR.
. "$(dirname "$0")/qlib.sh"
REPO_SLUG="${REPO_SLUG:-skaba89/dsig-ai-gateway}"
mkdir -p "$EVIDENCE_DIR"
ts=$(qts)

{
echo "# Audit Q01 - $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo
if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
  echo "## Branches"
  gh api "repos/$REPO_SLUG/branches" --paginate -q '.[] | "- `\(.name)` \(.commit.sha[0:8]) protegee=\(.protected)"'
  echo
  echo "## Protection de main"
  if out=$(gh api "repos/$REPO_SLUG/branches/main/protection" 2>&1); then echo '```'; echo "$out" | head -40; echo '```'
  else echo "- AUCUNE protection exploitable : $(echo "$out" | head -1)"; fi
  echo
  echo "## Pull requests ouvertes"
  gh pr list -R "$REPO_SLUG" --state open --json number,title,headRefName,baseRefName \
    -q '.[] | "- #\(.number) `\(.headRefName)` -> `\(.baseRefName)` : \(.title)"'
  echo
  echo "## Derniere execution CI par branche"
  gh run list -R "$REPO_SLUG" --limit 60 --json workflowName,headBranch,conclusion,status,createdAt \
    -q 'group_by(.headBranch + .workflowName)[] | max_by(.createdAt) | "- `\(.headBranch)` \(.workflowName) : \(.status)/\(.conclusion // "-")"'
  echo
fi
echo "## Divergences (commits uniquement a gauche / a droite)"
git -C "$REPO" fetch -q --all 2>/dev/null || true
for b in $(git -C "$REPO" for-each-ref --format='%(refname:short)' 'refs/remotes/origin/integration/*' 'refs/remotes/origin/feature/v11*'); do
  echo "- origin/main...$b : $(git -C "$REPO" rev-list --left-right --count "origin/main...$b" | awk '{print $1" / "$2}')"
done
echo
echo "## Workflows"
for f in "$REPO"/.github/workflows/*.yml; do
  echo "- $(basename "$f") : jobs=$(grep -cE '^  [a-z-]+:$' "$f") ; actions non epinglees par SHA=$(grep -cE 'uses: [^@]+@v[0-9]' "$f")"
done
echo
if command -v docker >/dev/null && docker info >/dev/null 2>&1; then
  echo "## VPS : projet $AI_PROJECT"
  docker ps -a --filter "label=com.docker.compose.project=$AI_PROJECT" \
    --format '- {{.Names}} {{.Image}} {{.Status}} [{{.Label "com.docker.compose.project.config_files"}}]'
  echo
  echo "## VPS : fichiers compose de $LIVE_DIR"
  for f in compose.yaml docker-compose.yml; do [[ -f "$LIVE_DIR/$f" ]] && echo "- $f present"; done
  [[ -f "$LIVE_DIR/compose.yaml" && -f "$LIVE_DIR/docker-compose.yml" ]] && \
    echo "- AMBIGUITE : Docker Compose lit compose.yaml ; docker-compose.yml est ignore sauf -f explicite"
  echo
  echo "## VPS : volumes du projet"
  docker volume ls -q --filter "label=com.docker.compose.project=$AI_PROJECT" | sed 's/^/- /'
  echo
  echo "## VPS : ports publies sur toutes les interfaces"
  docker ps --format '{{.Names}} {{.Ports}}' | grep -E '0\.0\.0\.0|\[::\]' | sed 's/^/- /' || echo "- aucun"
  echo
  echo "## VPS : memoire et OOM"
  echo "- MemAvailable : $(mem_available_mib) Mio ; swap : $(awk '/SwapTotal/{print int($2/1024)}' /proc/meminfo) Mio"
  echo "- oom_kill depuis le demarrage : $(awk '/^oom_kill /{print $2}' /proc/vmstat)"
  echo "- PSI memoire : $(tr '\n' ' ' < /proc/pressure/memory 2>/dev/null || echo indisponible)"
  echo
  echo "## VPS : secrets (droits uniquement, jamais le contenu)"
  find "$LIVE_DIR/secrets" -maxdepth 1 -type f -printf '- %f %m %u\n' 2>/dev/null
fi
} 2>&1 | tee "$EVIDENCE_DIR/audit-q01-$ts.md"
