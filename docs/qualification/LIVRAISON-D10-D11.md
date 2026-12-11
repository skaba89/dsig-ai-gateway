# Gouvernance et livraison du candidat D01–D12

## Contrôle des branches

Le 11 décembre 2026, l’API GitHub indique `protected=false` pour `main` et `integration/v21-v30`. La liste des rulesets est vide et la liste des collaborateurs renvoie `skaba89` avec le rôle `admin`. Les PR #82, #84 et #85 ont zéro relecture enregistrée.

Le propriétaire doit confirmer l’abonnement et activer une règle distincte pour chacune des deux branches. Exiger une PR, au moins une approbation par une personne disposant des droits requis et distincte de l’auteur et du dernier pousseur, la révocation des approbations obsolètes, la résolution des conversations et la mise à jour par rapport à la base. Interdire la suppression et les force-push et appliquer également les règles aux administrateurs. Sélectionner les checks Actions à déclenchement systématique qui portent des noms uniques. Les workflows filtrés par chemins restent des preuves de qualification vérifiées par la porte du candidat lorsqu’ils s’appliquent. [Documentation GitHub](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)

Après habilitation d’une personne indépendante, demander sa relecture depuis la PR et vérifier son identité GitHub, son état `APPROVED`, son `commit_id`, la base courante et les conversations. Utiliser le contrôle existant décrit dans [REVIEW-GATE.md](../REVIEW-GATE.md). Chaque nouvelle tête ou nouvelle combinaison tête/base exige la preuve correspondante.

## Preuves de livraison

- `release` construit les deux images en `linux/amd64` et associe à chaque image son identifiant de configuration, son digest en registre, sa provenance Buildx et le SHA-256 de sa SBOM. Le manifeste relie ces valeurs à l’arbre réellement construit, au run Actions et aux SHA tête/base lors d’une PR. [Documentation Docker](https://docs.docker.com/reference/cli/docker/buildx/build/#metadata-file)
- Le même job démarre l’image Gateway en lecture seule et vérifie `/healthz`, `/readyz` sans Ollama, Python 3.12, FastAPI, les langues OCR `fra` et `eng` et l’absence de pip. Le scan Trivy bloquant est conservé. La signature de PR est vérifiée avec une clé jetable dans le registre du runner.
- Le propriétaire autorise explicitement la gestion de la clé Cosign DSIG et l’accès en écriture à GHCR. La procédure de publication versionnée utilise la clé privée dans le secret GitHub existant, vérifie avec la clé publique DSIG et identifie chaque image par digest. La clé jetable a pour périmètre le registre du runner.
- Le workflow `backup-restore` valide l’archive chiffrée, son empreinte, le transfert SFTP authentifié et une restauration PostgreSQL et Valkey isolée. Joindre son rapport au run et mesurer le RTO de restauration et l’âge du point restauré. Les objectifs d’exploitation et le retour arrière sont documentés dans [PRA.md](../PRA.md).
- Avant toute fenêtre d’exploitation approuvée, vérifier la réserve de 3 Gio, les empreintes des configurations, les checks de disponibilité, les métriques et les alertes, puis relire le plan de retour arrière. Le préflight et le rollback utilisent les scripts existants. Cette campagne réalise les essais sur runner et sur environnements locaux autorisés.
