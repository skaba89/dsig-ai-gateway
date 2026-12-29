# Contrôleur de campagne locale

Utiliser cette API Python depuis un checkout de confiance, avec des commandes
approuvées et des worktrees secondaires propres déjà créés. Le contrôleur ne
crée aucune branche et ne publie rien. Les agents doivent créer leurs commits
dans leur propre worktree. Ils restent responsables des tests de leur lot.

```python
from agent_controller import campaign

result = campaign(
    plan, roots, commands, repository=repo, database=private_db,
    scope=authenticated_scope, campaign_id=stable_campaign_id,
    approve=check_grant, timeout=300, workers=2,
)
```

- Le plan suit le format de owners.json. Les fichiers déjà attribués dans ce
  registre restent réservés. Fournir un dictionnaire roots de chemins et un
  dictionnaire commands de listes d'arguments par lot.
- La fonction check_grant(job, argv, base) doit vérifier la portée authentifiée,
  les droits du lot, la branche, les chemins, la révision Git de départ et la
  commande exacte. Seul True accorde l'autorisation. Le contrôleur ne remplace
  ni l'authentification MCP ni un bac à sable.
- Conserver la base SQLite sur un disque local privé hors de tous les worktrees.
  Garder les mêmes identifiants de campagne et de lot à chaque reprise.
  Le délai en secondes s'applique séparément à la commande et à la revue.
- Le contrôleur réserve le worktree et les chemins logiques dans le dépôt
  principal. Les verrous sont coopératifs. Un autre processus doit employer la
  même convention. Une écriture hors périmètre est constatée après exécution.
- Un succès exige un code zéro, une branche propre descendante de la révision
  autorisée, un diff non vide dans le périmètre et une décision GO de S06.
  Les dépendances imposent un ordre sans transférer de commits.
- Pour failed, denied, timeout ou blocked, examiner la branche et les effets
  avant toute reprise. Un rejeu refusé reste en échec. Aucun retour arrière
  implicite, déverrouillage forcé ou renouvellement automatique de clé.

Depuis la racine du dépôt, exécuter
`python -B -m unittest discover -s dev-accelerator -p test_agent_controller.py`.
