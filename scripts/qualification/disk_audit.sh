#!/usr/bin/env bash
# R01-R05 - Inventaire disque du VPS, LECTURE SEULE, priorite CPU et E/S minimale.
#
#   disk_audit.sh [--out DIR] [--roots "/home/ubuntu /opt /srv /tmp /var/log"] [--depth 1]
#
# Ecrit des fichiers texte dans DIR (defaut : ./state/disk-audit-<horodatage>), a garder
# HORS du depot public (inventaire du VPS). N'affiche ni variables d'environnement, ni
# fichiers .env, ni secrets. N'appelle JAMAIS `docker buildx history` (plantage de
# dockerd 29.1.3) ni aucune commande de suppression. sudo est facultatif (`sudo -n`).
# Depuis Windows : disk_audit.ps1 -VpsHost copie qlib.sh et ce script, puis l'execute.
. "$(dirname "$0")/qlib.sh"

OUT="./state/disk-audit-$(date -u +%Y%m%dT%H%M%SZ)"
ROOTS="/home /opt /srv /tmp /var/log /var/cache /var/backups /root"
DEPTH=1
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    --roots) ROOTS="$2"; shift 2 ;;
    --depth) DEPTH="$2"; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "argument inconnu : $1" >&2; exit 64 ;;
  esac
done
mkdir -p "$OUT"
LOW="nice -n 19"
command -v ionice >/dev/null && LOW="$LOW ionice -c3"
SUDO=""
sudo -n true 2>/dev/null && SUDO="sudo -n"

run() {  # run <fichier> <timeout_s> <commande...>
  local f="$1" t="$2"; shift 2
  local rc=0
  { echo "\$ $*"; timeout "$t" $LOW "$@" 2>&1 || rc=$?; echo "[code $rc]"; } > "$OUT/$f"
}

run 01-df.txt 30 df -hT -x tmpfs -x devtmpfs -x overlay -x squashfs
run 02-df-inodes.txt 30 df -ih -x tmpfs -x devtmpfs -x overlay -x squashfs
run 03-lsblk.txt 30 lsblk
run 04-free.txt 10 free -h
run 05-swap.txt 10 swapon --show
run 06-journal.txt 30 journalctl --disk-usage
if command -v docker >/dev/null; then
  run 10-docker-df.txt 120 docker system df
  run 11-docker-df-v.json 300 docker system df -v --format '{{json .}}'
  run 12-docker-ps-size.txt 300 docker ps -a --size --format '{{.Names}}\t{{.Status}}\t{{.Size}}\t{{.Image}}'
  run 13-docker-images.txt 60 docker image ls --format '{{.Repository}}:{{.Tag}}\t{{.ID}}\t{{.Size}}\t{{.CreatedSince}}'
  run 14-docker-volumes.txt 60 docker volume ls
  run 15-docker-stats.txt 60 docker stats --no-stream --format '{{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}'
  run 16-docker-daemon.txt 30 docker info --format '{{.ServerVersion}} {{.Driver}} {{json .DriverStatus}} logdriver={{.LoggingDriver}}'
fi
# Type de systeme de fichiers de chaque racine : un tmpfs (souvent /tmp) occupe la RAM
# et le swap, pas le disque ; il est mesure a part et jamais compte dans le disque.
for r in $ROOTS; do
  [ -d "$r" ] && printf '%s\t%s\n' "$(findmnt -n -o FSTYPE --target "$r")" "$r"
done > "$OUT/19-roots-fstype.txt"
# Repertoires (un niveau), meme systeme de fichiers, du plus gros au plus petit.
{
  for r in $ROOTS; do
    [ -d "$r" ] || continue
    case "$(findmnt -n -o FSTYPE --target "$r")" in tmpfs|devtmpfs|ramfs) continue ;; esac
    timeout 600 $LOW $SUDO du -x --max-depth="$DEPTH" --block-size=1M "$r" 2>/dev/null || true
  done | sort -rn | head -150
} > "$OUT/20-du.txt"
if [ -n "$SUDO" ]; then
  # Journaux des conteneurs et magasin Docker (tailles seulement).
  $SUDO sh -c 'ls -l /var/lib/docker/containers/*/*-json.log 2>/dev/null' \
    | awk '{print $5, $NF}' | sort -rn | head -20 > "$OUT/21-container-logs.txt"
  timeout 600 $LOW $SUDO du -sx --block-size=1M /var/lib/docker/volumes /var/lib/docker/containers \
    /var/lib/docker/buildkit /var/lib/containerd 2>/dev/null > "$OUT/22-docker-dirs.txt" || true
  # Fichiers supprimes encore ouverts, sur disque (pas tmpfs/memfd), dedoublonnes par inode.
  $SUDO lsof -nP +L1 2>/dev/null | awk 'NR>1 && $6 ~ /^[0-9]+,[0-9]+$/ && $6 !~ /^0,/ {
      if (!($8 in s)) { s[$8]=$7; c[$8]=$1 } } END { for (k in s) print s[k], c[k], k }' \
    | sort -rn | head -30 > "$OUT/23-deleted-open.txt"
  # Modeles Ollama : liste des manifestes dans les volumes, sans lire leur contenu.
  $SUDO sh -c 'find /var/lib/docker/volumes -maxdepth 10 -type f -path "*/models/manifests/*" 2>/dev/null' \
    | sed 's#.*/models/manifests/##' | sort -u > "$OUT/24-ollama-manifests.txt"
fi
# Caches de developpement de l'utilisateur courant.
{
  for d in "$HOME/.cache" "$HOME/.npm" "$HOME/.local/share/claude/versions" "$HOME/.codex/packages" \
           "$HOME/.cache/pip" "$HOME/.cache/huggingface" "$HOME/.cache/ms-playwright" "$HOME/.local/share/uv"; do
    if [ -d "$d" ]; then timeout 120 $LOW du -s --block-size=1M "$d" 2>/dev/null || true; fi
  done
} | sort -rn > "$OUT/30-dev-caches.txt"
# Depots et arbres de travail git (taille et derniere modification).
{
  { find "$HOME" -maxdepth 3 -name .git -printf '%h\n' 2>/dev/null || true; } \
    | while read -r w; do printf '%s\t%s\t%s\n' "$(timeout 120 $LOW du -s --block-size=1M "$w" 2>/dev/null | cut -f1)" \
        "$(date -u -r "$w" +%F)" "$w"; done | sort -rn | head -80
} > "$OUT/31-worktrees.txt"
echo "inventaire ecrit dans $OUT (a garder hors du depot public)"
