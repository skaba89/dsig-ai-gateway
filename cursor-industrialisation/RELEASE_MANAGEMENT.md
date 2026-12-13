# Release management

États : `development`, `candidate`, `qualified`, `approved`, `deployed`, `retired`.

Une transition saute un état est refusée. `qualified` exige des tests unitaires et d'intégration réussis et trois contrôles de sécurité réussis (secrets, dépendances, image). `approved` exige un approbateur et une date. `deployed` est refusé par ce paquet : une release qualifiée n'est pas autorisée en production.

Le manifeste de référence est `contracts/release-manifest.schema.json`. Il porte l'application, la version, le SHA, le digest, les migrations, la version de rollback et le statut.

Schéma JSON et machine d'états sont les contrôles automatiques. Il n'existe pas, dans cette campagne, de release promue.
