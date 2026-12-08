#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p backups
# Configuration et cles uniquement, poids retelechargeables. Chiffrer avant export.
tar -czf "backups/config-$(date -u +%Y%m%dT%H%M%SZ).tar.gz" compose.yaml app secrets scripts
