# Standard de rollback

`rollback.plan` prépare un plan et ne l'exécute pas.

| Couche | Automatique dans le plan | Action |
|---|---|---|
| Frontend, backend, image | sélection du digest précédent | aucun pull ni redémarrage |
| Configuration | non | relecture du commit précédent |
| Base, migration réversible | non | revue humaine d'une down revision |
| Base, migration irréversible | non | restauration d'une sauvegarde vérifiée |

Le plan ne promet pas un rollback automatique de base de données. Une migration irréversible est marquée `data_loss_possible`. Aucun test n'a été joué contre une base de production. Les essais sont des objets Python en mémoire.
