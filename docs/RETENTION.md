# Politique de rétention (V13)

Valeurs par défaut **proposées**, à valider contractuellement par DSIG. Les
minimums sont imposés en base (une purge totale accidentelle est refusée).

| Donnée | Défaut | Variable | Minimum imposé | Mécanisme |
|---|---|---|---|---|
| Prompts et réponses de `/v1/chat` | non conservés | — | — | jamais écrits |
| Documents d'extraction synchrone | non conservés | — | — | traitement en mémoire |
| Travaux terminés (`succeeded`, `cancelled`, `dead_lettered`) | 30 jours après fin | `RETENTION_JOBS_DAYS` | 1 jour | `retention_purge` ; les travaux en cours ne sont jamais purgés |
| Documents RAG + fragments + vecteurs | 365 jours | `RETENTION_DOCUMENTS_DAYS` | 1 jour | `retention_purge` (fragments en cascade) |
| Évènements d'usage (facturation) | 400 jours | `RETENTION_USAGE_DAYS` | 31 jours | `retention_purge` |
| Journal d'audit (dont approbations de workflows, V27) | 3 650 jours (10 ans) | `RETENTION_AUDIT_DAYS` | 365 jours | `audit_retention_purge` (propriétaire seul) ; UPDATE toujours refusé ; une ligne n'est supprimable que plus ancienne que la rétention, et chaque purge laisse `audit.retention_purge` avec le nombre de lignes. V22 : chaque purge (`retention.purge`) et chaque effacement (`tenant.erase`) y laisse une ligne avec les compteurs, dans la même transaction |
| Compteurs de quotas (Valkey) | fin de période + 1 jour | — | — | expiration automatique |
| Sauvegardes | selon V18 | — | — | rotation des archives chiffrées |

Commandes (profil Enterprise, exécutées par l'exploitant) :

```bash
PROFILE=enterprise bash scripts/31-retention.sh                       # purge planifiée (cron quotidien)
PROFILE=enterprise CONFIRM_ERASE=<slug> bash scripts/31-retention.sh erase <slug>   # fin de contrat / effacement
```

`tenant_purge_data` efface documents, fragments et travaux du tenant ; l'usage
(facturation) et l'audit sont conservés. Une sauvegarde antérieure contient
encore les données : la rotation des sauvegardes (V18) termine l'effacement.

Ces fonctions ne sont exécutables que par le propriétaire de la base : le rôle
applicatif `dsig_app` reçoit `permission denied` (testé).
