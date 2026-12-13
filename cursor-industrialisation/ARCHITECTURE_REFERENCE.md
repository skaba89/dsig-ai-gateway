# Architecture de référence DSIG

Cible commune aux SaaS DSIG, compatible avec le VPS actuel (Docker Compose, pas de Kubernetes).

```text
Internet
  -> Caddy (réseau edge, ports publiés)
    -> API et frontend (réseau private, sans port hôte)
      -> PostgreSQL ou PostGIS
      -> Redis
      -> worker
      -> stockage objet compatible S3 / MinIO
      -> DSIG AI Gateway (déjà dans ce dépôt)
```

Ollama reste derrière la passerelle, sur l'hôte qui a la capacité mesurée. Cette campagne ne le démarre pas.

| Besoin | Service commun | Isolation |
|---|---|---|
| Interface | frontend statique non privilégié | réseau private |
| API | processus non-root, healthcheck | tenant dans l'application |
| Données | PostgreSQL, extension PostGIS si le produit est géospatial | base et rôle par produit |
| File | Redis sans persistance par défaut | base logique par produit |
| Jobs | worker séparé de l'API | même contrat d'identité |
| Documents | contrat S3/MinIO, pas le bucket de sauvegarde | quota et tenant |
| Identité | contrat commun, sans remplacer l'existant | organisation et tenant |
| Notifications métier | bibliothèque simulée ici | distinctes du SMTP d'infrastructure |
| IA | SDK `dsig_gateway` | clé côté serveur uniquement |

Les budgets CPU, RAM et disque des templates sont des déclarations. Ils ne sont pas des mesures du VPS.
