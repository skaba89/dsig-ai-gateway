# Qualification privée V7.7

Depuis une copie dédiée, propre et approuvée de main sur dsig-ai-node-01, jamais depuis le répertoire de production. Vérifier les images installées, les six modèles, le répertoire root privé /opt/dsig-perf-demo/reports et la configuration GSP synthétique du [runbook V7.5](FINAL99_V75_RUNBOOK.md). Installer préalablement age, openssl et les prérequis V7 dans l'environnement autorisé. Aucun téléchargement de modèle. Réserver une fenêtre exclusive.

```bash
runner=scripts/DSIG_FINAL99_V7_7.sh
bash "$runner" --audit
bash "$runner" --self-test
# SHA doit provenir de la validation de main
bash "$runner" --preflight "$SHA"
bash "$runner" --run "$SHA" all
```

Les deux dernières commandes exigent root sur la cible. Reprendre explicitement avec le répertoire parent de run-XXXXXXXX affiché.

```bash
bash "$runner" --run "$SHA" integration "$REPORT"
```

Ordre static, integration, historical, independent, runtime, multimodel, gsp. Static inclut les tests BQE et RAG locaux. Integration utilise PostgreSQL et Valkey jetables. Runtime et multimodel exigent integration. Toute modification du SHA, de la configuration ou du catalogue impose un rapport neuf. Les étapes réutilisées restent PARTIAL. Pour une preuve fraîche, relancer sans répertoire.

Sur alerte, interrompre avec TERM, vérifier snapshots et inventaire des seules ressources candidates. Ne pas relancer tant que santé, espace ou empreintes divergent. Examiner gates.tsv et les journaux privés. En supervision, corréler erreurs par modèle, attente et latence aux ressources et à la disponibilité Valkey/Ollama. Tester Telegram uniquement sur canal approuvé. Ne pas changer le SHA de production attendu pour débloquer une exécution.

Chaque tentative conserve son propre fichier gates.tsv filtré à côté de report.json et report.md.
Vérifier son empreinte avec `sha256sum gates.tsv` dans le répertoire run-XXXXXXXX et comparer à
`evidence_sha256`. Le champ `source_sha256` désigne la table brute fraîche avant filtrage.
Les entrées absentes ou ambiguës restent bloquées. Une reprise ne modifie pas ces fichiers.
En cas de SIGINT ou SIGTERM pendant l'attente, le superviseur attend l'arrêt du lanceur puis
écrit un bilan interrompu avec code 130 ou 143. Une coupure brutale peut empêcher cette écriture.

## Décision de la campagne complète

Le niveau de charge par défaut reste 2. Sur un nouveau répertoire de qualification et après vérification de la capacité, définir V77_MAX_CONCURRENCY à 4 ou 8 uniquement pour le profil approuvé. Le lanceur strict transmet cette limite au benchmark multimodèle. Les paliers sont cumulatifs. Le validateur compare le plan demandé et les groupes observés. Le délai de surveillance de deux heures par étape reste applicable. Un arrêt sous pression impose une investigation avant nouvel essai.

Pour une étape isolée, le code de sortie décrit les contrôles demandés. Pour all, il est également non nul si le verdict technique est NO-GO. Le champ generation_review distingue les erreurs par modèle sur le corpus historique, les preuves bloquées et les résultats à revoir. Même un sans-faute exige une recette métier indépendante. Lire aussi technical et technical_blockers dans report.json. Un GO technique couvre exclusivement le profil mesuré et nécessite une exécution all fraîche des sept étapes, les six modèles, les instantanés concordants, les fichiers et leurs empreintes vérifiés et un classement synthétique BGE sans ambiguïté. Une reprise partielle ne peut pas produire ce GO. Une empreinte détecte une modification accidentelle et ne remplace pas une signature indépendante.

CAP 85 reste NO-GO en attente des preuves externes listées sous cap85_pending. Aucune valeur du rapport ne déclenche de déploiement. Les validations de performance, de sécurité, de continuité et de recette métier restent indépendantes de la réussite technique.
