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
