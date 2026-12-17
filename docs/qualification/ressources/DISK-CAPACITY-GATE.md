# Gate de capacité disque (R16, R28, R29)

Outil : [`scripts/qualification/capacity_gate.py`](../../../scripts/qualification/capacity_gate.py),
lecture seule, sans dépendance. Il complète `vps_guard.py` (mémoire, PSI, CPU, plancher
disque de 5 Gio) : `vps_guard` surveille, `capacity_gate` décide **avant** un déploiement.

## Politique

| Niveau | Condition (la plus sévère l'emporte) | Code retour | Conséquence |
|---|---|---:|---|
| NORMAL | occupation < 70 % | 0 | — |
| SURVEILLANCE | 70 à 75 % | 0 | mesure hebdomadaire |
| ALERTE | ≥ 75 % (actuel **ou au pic**) | 1 | plan de nettoyage à présenter |
| CRITIQUE | ≥ 85 %, ou libre au pic < réserve cible | 2 | déploiement seulement avec accord explicite |
| BLOQUÉ | ≥ 90 %, ou libre au pic < plancher (5 Gio) | 3 | aucun nouveau déploiement |

Réserve cible : 20 Gio « lorsque la capacité le permet », plafonnée à 20 % du disque.
Tous les seuils sont réglables par variable d'environnement (`DSIG_DISK_*`), consignée
dans la preuve.

## Le pic, pas l'espace libre du moment

Le moteur Docker du VPS utilise le magasin d'images containerd : les couches
**compressées restent sur disque** à côté des couches décompressées. Une image de
250 Mo compressés coûte donc environ 250 + 625 Mo durablement.

```
pic = téléchargement + décompression (ratio 2,5 si inconnue)
    + migrations (espace temporaire PostgreSQL : ≈ 2 × la plus grosse table réécrite)
    + sauvegarde locale avant déploiement
    + rollback (0 si l'image précédente reste locale, sinon sa taille)
    + journaux (200 Mio par défaut)
    + marge 10 %
```

Conserver l'image précédente ne coûte rien de plus au moment du déploiement : elle est
déjà sur disque. Ce qui coûte, c'est de la supprimer puis de devoir la re-télécharger
pour un retour arrière : d'où la règle « image N-1 conservée » du plan de nettoyage.

## Usage

```bash
# Avant un déploiement : taille compressée lue dans le manifeste GHCR
python3 scripts/qualification/capacity_gate.py --path / --pull-mib 250 --backup-mib 400 --migration-mib 200
# En CI ou par minuterie : sortie JSON, code retour exploitable
python3 scripts/qualification/capacity_gate.py --path / --json
```

Brancher le code retour dans la procédure de livraison : `≥ 2` arrête la procédure
tant que DSIG n'a pas donné son accord écrit ; `3` l'arrête sans exception.

## Alertes légères

Aucune nouvelle pile de supervision. Deux options déjà disponibles :

1. la minuterie systemd de `vps_guard.py` (déjà qualifiée en Q03) peut appeler
   `capacity_gate.py --json` et écrire une ligne JSON par heure ;
2. la règle Prometheus `DisqueBas` de `deploy/observability/alerts.yml` (V17)
   n'alerte aujourd'hui qu'à moins de 15 % libre (85 % utilisés) : proposer au
   propriétaire V17 trois règles 75/85/90 % (PR séparée, ce fichier ne relève pas de
   ce lot). La pile d'observabilité n'est pas déployée sur le VPS : l'option 1 suffit.
