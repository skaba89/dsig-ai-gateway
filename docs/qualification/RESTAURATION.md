# Sauvegarde et restauration (Q05)

Scripts : `q05-backup.sh` (sauvegarde chiffrée), `q05-restore-test.sh`
(restauration isolée chronométrée), `backup_tools.py` (manifeste, rétention,
inventaire des modèles, rapport RPO/RTO).

## Contenu d'une sauvegarde

| Composant | Fichier | Remarque |
|---|---|---|
| Configuration et secrets | `config.tar` | `compose*.yaml`, `.env`, `secrets/`, `state/`, `app/`, `scripts/` |
| Base PostgreSQL | `db.dump` (`pg_dump -Fc`) | profil Enterprise ; **inclut les données RAG** (tables pgvector V06) |
| Contrôle de la base | `db-counts.tsv` | nombre exact de lignes par table, comparé après restauration |
| Inventaire des modèles | `models.json` | nom, digests et tailles des couches ; les poids (8,8 Gio) sont retéléchargeables (`ollama pull`) et vérifiables par digest |
| Intégrité | `SHA256SUMS`, `manifest.json` | le manifeste (sans secret) est aussi conservé en clair à côté de l'archive |

L'archive `dsig-ai-<ts>.tar.gpg` est chiffrée vers une **clé publique** : le VPS
ne détient pas de quoi la déchiffrer. Son empreinte est dans `…tar.gpg.sha256`.
Sans destinataire de chiffrement, le script **refuse** de s'exécuter. Avec `age`
installé, `BACKUP_AGE_RECIPIENT` est aussi accepté.

## Mise en place (une fois)

```bash
# Sur un poste DSIG hors VPS : clé de sauvegarde (la clé privée ne quitte pas ce poste)
gpg --quick-gen-key "DSIG AI backup" ed25519 cert 0
gpg --quick-add-key <FPR> cv25519 encr 0
gpg --export --armor <FPR> > dsig-ai-backup.pub.asc   # à copier sur le VPS
# Sur le VPS
gpg --import dsig-ai-backup.pub.asc
```

Backblaze B2 : la CLI `b2` est déjà installée et utilisée sur le VPS.
Créer un **bucket dédié** et une clé applicative limitée à ce bucket, sans droit
de suppression, avec Object Lock ou une règle de cycle de vie. Rétention distante
conseillée : conserver les versions 180 jours, masquer après 35 jours.

## Exécution

```bash
export BACKUP_GPG_RECIPIENT=<FPR>
export B2_BUCKET=<bucket-dedie> B2_PREFIX=dsig-ai-gateway   # optionnel
bash scripts/qualification/q05-backup.sh
# Rétention locale GFS 7 jours / 4 semaines / 6 mois (affichage seul, sans PRUNE=1)
PRUNE=1 bash scripts/qualification/q05-backup.sh
```

Après envoi, le SHA-1 calculé par B2 est comparé au SHA-1 local. Un écart fait
échouer le script.

Planification suggérée : un timer systemd quotidien à 02:30 UTC (après les
sauvegardes de 02:15 déjà présentes pour `dsig-rec`).

## Restauration isolée (test chronométré)

```bash
# sur une machine de restauration disposant de la clé privée, ou sur le VPS avec une clé de TEST
bash scripts/qualification/q05-restore-test.sh /home/ubuntu/dsig-ai-backups/dsig-ai-<ts>.tar.gpg
bash scripts/qualification/q05-restore-test.sh b2://<bucket>/dsig-ai-gateway/dsig-ai-<ts>.tar.gpg
```

Contrôles enregistrés dans `restore-<ts>.json` :

- empreinte de l'archive ;
- déchiffrement ;
- `SHA256SUMS` interne ;
- présence de la configuration ;
- `keys.json` en 0600 ;
- `docker compose config` sur un projet isolé `dsig-ai-restoretest-<ts>` ;
- `pg_restore` dans un PostgreSQL **jetable** (`--network none`, données en
  tmpfs, `--rm`, 768 Mio), puis comparaison des comptages par table ;
- inventaire des modèles.

Rien n'est restauré sur l'installation en service.

## RPO / RTO

- **RTO mesuré** : durée réelle entre le début du test et la fin des contrôles
  (`rto_measured_s`).
- **RPO** : âge de la sauvegarde au moment de la restauration
  (`rpo_backup_age_s`). Le RPO garanti est la période de sauvegarde, soit 24 h
  avec un passage quotidien.
- Restauration complète en production : RTO du test, plus le retéléchargement
  éventuel des modèles (8,8 Gio), plus `q04-migrate.sh apply`.

## Vérifié à ce jour

- **Aller-retour complet testé en CI** (`test_q_backup.py`) : clé GPG
  éphémère, sauvegarde d'une installation synthétique, archive sans secret en
  clair et en 0600, restauration réussie, **altération d'un octet détectée**,
  refus sans destinataire, rétention GFS.
- **Non exécuté sur le VPS** : il faut votre clé publique de sauvegarde et le
  nom du bucket B2. Aucun RTO de production n'est donc encore mesuré.
