# Plan de reprise d'activité (PRA) — V18

## Ce qui est sauvegardé (`scripts/10-backup.sh`)

| Élément | Méthode | Profil |
|---|---|---|
| Configuration, scripts, `.env`, `secrets/` | archive tar | tous |
| Base PostgreSQL (schéma, RLS, données) | `pg_dump -Fc` (lecture, aucun arrêt) | Enterprise |
| Valkey (file, quotas, flux d'usage) | `valkey-cli --rdb` | Enterprise |
| Comptages par table + version Alembic | `db.counts` dans le manifeste | Enterprise |
| Poids des modèles | **non sauvegardés** (retéléchargeables, `state/models.lock`) | — |

Chaque sauvegarde produit `manifest.json` (empreinte SHA-256 et taille de chaque
fichier, commit Git, comptages), est **chiffrée avec age** vers une clé
publique (la clé privée reste hors du serveur : un serveur compromis ne permet
pas de lire les sauvegardes passées), puis optionnellement copiée avec rclone
vers un stockage compatible Backblaze B2, avec vérification après copie et
`--immutable` (pas d'écrasement). Un export distant d'une archive non chiffrée
est refusé. Rotation locale : `BACKUP_KEEP` (défaut 7), limitée aux archives
de ce script.

## Mise en place (exploitant)

```bash
sudo apt-get install age rclone
age-keygen -o dsig-backup-identity.txt        # À CONSERVER HORS DU VPS (coffre DSIG)
age-keygen -y dsig-backup-identity.txt > /opt/dsig-ai-gateway/secrets/backup-recipients.txt
rclone config                                  # remote B2 "b2dsig" (clé d'application B2 à droits limités)
BACKUP_AGE_RECIPIENTS=secrets/backup-recipients.txt BACKUP_REMOTE=b2dsig:dsig-ai-backups \
  PROFILE=enterprise bash scripts/10-backup.sh
```

Planification suggérée : quotidienne (RPO cible ≤ 24 h), via timer systemd.

## Restauration

1. **Test de restauration isolé** (sans risque, à faire au moins mensuellement) :
   `BACKUP_AGE_IDENTITY=<clé privée> bash scripts/18-restore-test.sh backups/dsig-ai-<ts>.tar.age`
   — conteneur PostgreSQL sans réseau, données en mémoire ; vérifie empreintes,
   `pg_restore`, comptages et fichier Valkey ; écrit `state/restore-<ts>.json`
   (RTO mesuré, RPO au moment du test).
2. **Restauration réelle** (incident) : procédure manuelle, après décision DSIG :
   déchiffrer, restaurer `secrets/` et `.env`, recréer le volume PostgreSQL
   **dans un nouveau volume nommé** (jamais par écrasement de l'existant),
   `pg_restore`, redémarrer, `scripts/14-qualification.sh`.

## Mesures obtenues

| Environnement | Données | RTO | Source |
|---|---|---|---|
| Runner GitHub (2 vCPU) | 5 tenants, 1 000 documents, 10 000 évènements d'usage, 500 clés Valkey | voir le résumé du workflow `backup-restore` | CI |
| VPS OVH | — | **non mesuré** | à exécuter par l'exploitant |

Objectifs proposés (à valider) : RPO ≤ 24 h, RTO ≤ 2 h pour la Gateway.
La copie distante B2 réelle n'a **pas** été testée (le chemin rclone est
testé en CI vers un répertoire local).

## Retour arrière applicatif

`scripts/11-update.sh` sauvegarde puis marque l'image courante ;
`scripts/12-rollback.sh` remet l'image précédente sans toucher aux volumes.
