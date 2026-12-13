# Contrat de déploiement

Chaque produit est décrit par `contracts/deployment-manifest.schema.json` et contrôlé par `dsig_industrialisation.admission`.

Champs obligatoires : identifiant, version, classification des données, domaines, services, sauvegarde, rollback, migrations, budget de stockage.

Chaque service déclare l'image sans tag `:latest`, le digest `sha256`, les ports, les dépendances au format `produit/service`, les noms de variables (jamais les valeurs), les volumes, le healthcheck, les budgets CPU et RAM, et l'utilisateur non-root.

`contracts/examples/gestion-scolaire.manifest.json` est un exemple. Sa restauration n'est pas marquée comme testée : l'admission retourne `admitted_with_warnings`, pas un feu vert de production.

Les digests de l'exemple sont des marqueurs de format. Ils ne désignent aucune image publiée.
