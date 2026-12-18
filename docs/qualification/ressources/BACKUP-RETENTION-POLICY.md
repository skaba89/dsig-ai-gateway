# Rétention des sauvegardes (R04, R26, R27)

Complète, sans les répéter, [PRA.md](../../PRA.md) (sauvegarde V18 vers B2, rclone,
restauration) et [RETENTION.md](../../RETENTION.md) (durées de conservation des données
personnelles).

## Règles

| Règle | Valeur |
|---|---|
| Sauvegardes locales sur le VPS | 7 quotidiennes au plus par base ; jamais moins d'**une** sauvegarde locale valide et restaurée |
| Copie distante (B2, déjà autorisé) | 7 quotidiennes, 4 hebdomadaires, 6 mensuelles |
| Chiffrement | obligatoire avant envoi (`age` ou chiffrement côté client rclone `crypt`) ; clé hors du VPS |
| Empreintes | SHA-256 calculée avant envoi, revérifiée après copie, consignée |
| Clé B2 | clé d'application limitée à un seul compartiment ; écriture sans suppression pour l'agent de sauvegarde ; la purge passe par les règles de cycle de vie B2 |
| Données clients | aucun envoi sans base légale et accord écrit du client (DPIA pour les mineurs, GSP) |
| Coût | B2 facture le stockage et le téléchargement : relever chaque mois le volume stocké et le coût réel |

## Ordre de suppression d'une sauvegarde locale

Une sauvegarde locale ne peut être supprimée que si : (1) une copie distante existe,
(2) son empreinte a été revérifiée après copie, (3) une sauvegarde **plus récente** a
été restaurée avec succès en environnement isolé. Sinon : INTERDIT.

## Restauration réelle (R27)

Le runner GitHub (`backup-restore.yml`) restaure des données synthétiques (RTO 1,6 s,
RPO 2 s, G22). La restauration d'une vraie sauvegarde SaaS sur le VPS, dans un projet
Compose isolé, sans port publié, reste **à faire** avec l'accord de DSIG ; elle exige
environ 2 × la taille de la base en espace libre, à vérifier avec
`capacity_gate.py --backup-mib`.
