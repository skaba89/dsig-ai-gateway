# DSIG AI Evaluation Center

Le centre importe les rapports d'évaluation existants dans un registre local
hors ligne. Chaque preuve porte le SHA Git complet évalué, l'horodatage de l'exécution,
le profil d'exécution, la source et sa conclusion. Les empreintes SHA-256 des
rapports et des fichiers de corpus figurent dans une enveloppe JSON versionnée.
Le même import produit le même identifiant. Le registre confirme l'intégrité de
la copie enregistrée à la lecture. Il conserve les métadonnées et les mesures
agrégées. Les réponses et les erreurs détaillées restent dans les artefacts
sources.

| Suite | Rapports acceptés | Mesures comparées |
|---|---|---|
| RAG | `rag-eval.json` | Rappel et MRR par mode, taux liés aux réponses et aux citations, refus hors corpus, réponses non fondées, latence médiane et pic mémoire Ollama |
| Documents | `doc-eval-*.json` | Exactitude du type, précision, rappel et F1 des champs par format, durée totale du corpus |

Une mesure absente est représentée par `null`. Un rapport partiel reste
consultable dans l'historique. La comparaison accepte le même profil
d'exécution et les mêmes empreintes de corpus, avec des effectifs identiques
lorsqu'ils figurent dans les deux rapports. Les comparaisons portent sur la
révision, les modèles et les artefacts réellement importés.

## Importer puis comparer

Recueillir le SHA Git, la date, l'environnement et la conclusion depuis le
journal de mesure. Pour GitHub Actions, ces éléments sont inspectables avec
`gh run view`. Télécharger ensuite l'artefact de la suite et récupérer les
fichiers du corpus à la révision mesurée. Lorsque le protocole de mesure doit
rester identique, fournir également son fichier via un autre `--corpus`.

```bash
gh run view 48384213410 --repo skaba89/dsig-ai-gateway \
  --json headSha,createdAt,conclusion,url
gh run download 48384213410 --repo skaba89/dsig-ai-gateway \
  --name rag-eval --dir reports/evaluation-inputs/rag

python scripts/evaluation_center.py --store state/evaluation record \
  --suite rag --commit 7c00e866f151cf7bfac4efb8cdd254de699c4872 \
  --measured-at 2026-12-09T19:17:59Z \
  --environment github-actions-ubuntu-24.04-cpu-ollama-0.40.21-2g \
  --source https://github.com/skaba89/dsig-ai-gateway/actions/runs/48384213410 \
  --source-result success --corpus tests/rag_eval/corpus.json \
  reports/evaluation-inputs/rag/rag-eval.json

python scripts/evaluation_center.py --store state/evaluation history --suite rag
python scripts/evaluation_center.py --store state/evaluation compare ID_BASE ID_CANDIDAT --check
```

Pour les documents, utiliser `--suite documents`, fournir
`tests/doc_eval/corpus.py` via `--corpus` et les trois rapports
`doc-eval-pdf_texte.json`, `doc-eval-docx.json` et `doc-eval-scan.json` de
l'artefact `doc-eval-report`. Le profil d'exécution doit identifier le moteur
OCR et l'environnement effectivement utilisés. Le registre est autonome.
Sauvegarder ses fichiers JSON avec les artefacts originaux pour permettre une
reprise et une vérification hors ligne.

Une comparaison signale toute régression numérique d'un indicateur de
qualité comparé. Les seuils obligatoires proviennent uniquement des rapports
sources. Un seuil changé, une preuve obligatoire manquante, un résultat sous
le seuil ou une exécution sans conclusion de succès bloque la comparaison.
Les latences et le pic mémoire sont informatifs. Avec `--check`, le code
de sortie vaut 0 pour une comparaison sans blocage, 1 si elle bloque et 2
si la preuve est invalide, illisible ou incomparable. Un résultat sans
blocage couvre le corpus et l'environnement importés. La qualification OVH
et l'évaluation sur un corpus métier exigent leurs propres mesures.

## Vérification sur les preuves CI existantes

- Deux rapports RAG produits avec le même corpus, le même protocole et le même
  profil ont été importés. Le rappel@3 vectoriel reste à 0,972 et le MRR@5
  vectoriel à 0,959. La comparaison signale le passage du MRR@5 hybride de
  0,870 à 0,867 comme un recul numérique de 0,003.
  [Exécution de référence](https://github.com/skaba89/dsig-ai-gateway/actions/runs/48377748095)
  · [Exécution comparée](https://github.com/skaba89/dsig-ai-gateway/actions/runs/48384213410)
- Le rapport documentaire contient 42 documents et 138 champs attendus par
  format. Les trois exactitudes de type valent 1,0000. Le F1 vaut 1,0000 pour
  PDF texte et DOCX, et 0,9928 pour les scans Tesseract. Les durées de 0,2 s,
  0,7 s et 10,8 s couvrent chaque corpus entier sur le runner.
  [Exécution documentaire](https://github.com/skaba89/dsig-ai-gateway/actions/runs/48362816828)
