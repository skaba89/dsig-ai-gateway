# Qualification métier (Q07)

Jeux **100 % synthétiques** générés par `scripts/qualification/make_datasets.py`
avec une graine fixe (20261208). Ils sont versionnés dans
`tests/qualification/datasets/`. Les tests vérifient :

- que les fichiers sont identiques à la sortie du générateur ;
- que chaque ligne porte `synthetic: true` ;
- qu'ils ne contiennent ni adresse e-mail ni numéro de téléphone ;
- que les vérités terrain sont cohérentes (HT + TVA 18 % = TTC).

Toutes les sociétés sont fictives.

| Domaine | Jeu | Volume | Métrique | Évaluateur |
|---|---|---|---|---|
| OCR de factures | `invoices.jsonl`, rendu PDF + PNG 150 dpi (`--render-pdf`) | 30 | CER (distance de Levenshtein / longueur) | `/v1/documents/extract` de la passerelle Enterprise (Tesseract V05) |
| Extraction structurée | `invoices.jsonl` | 30 | exactitude par champ (numéro, date ISO, fournisseur, HT, TVA, TTC, devise), taux de JSON valide | LLM |
| Appels d'offres | `tenders.jsonl` | 10 avis, 40 questions | exactitude (date limite, garantie, délai, référence) | LLM |
| Recherche RAG | `rag_corpus.jsonl`, `rag_questions.jsonl` | 16 documents, 24 questions annotées | rappel@1, rappel@3, MRR | bge-m3 (`/api/embed`) |
| Classification des dépenses | `expenses.jsonl` | 64, 8 catégories | exactitude, F1 macro | LLM |
| Prévisions | `forecast.jsonl` | 3 séries mensuelles (48 + 6) | MAE et MAPE contre la référence naïve saisonnière | `dsig_ml.forecast` (Holt-Winters) si l'image ML est installée |
| Détection d'anomalies | `anomalies.jsonl` | 2 × 200 relevés L/100 km, 6 anomalies injectées (7 à 20 L) | précision, rappel, F1 | z-score robuste (MAD, repli sur l'écart moyen si MAD = 0) et `dsig_ml` IsolationForest si installé |
| Réponses en français | `french.jsonl` | 8 consignes | score FR et pertinence (mots attendus) | LLM ; réponses archivées pour relecture |

## Exécution

```bash
bash scripts/qualification/q07-business.sh                                 # qwen3:0.6b + bge-m3, sous garde-fou
TASKS=rag,expenses LIMIT=10 bash scripts/qualification/q07-business.sh     # sous-ensemble
# OCR, après migration Enterprise (clé de scope documents:write, jamais en argument)
GATEWAY_URL=http://127.0.0.1:18080 QUAL_KEY=… TASKS=ocr bash scripts/qualification/q07-business.sh
# Prévisions et anomalies avec dsig_ml (image ML) : python -m pip install -r ml/requirements.txt
```

## Résultats déjà mesurés (hors IA, sur le VPS, 2026-12-08)

Seules les références statistiques, sans modèle, ont été exécutées :

- **Prévisions, référence naïve saisonnière** : MAE 11,82 / 16,83 / 2,21 ;
  MAPE 7,5 % / 3,7 % / 3,3 %. C'est le seuil que `dsig_ml` doit battre.
- **Anomalies, z-score robuste** : F1 0,91 (rappel 5/6) et 1,00. Les deux
  séries ne sont donc pas triviales.

Les tâches LLM, RAG et OCR attendent le démarrage d'Ollama
(voir [BENCHMARK.md](BENCHMARK.md)).

Limite : un jeu synthétique qualifie la chaîne et compare des modèles. Il ne
remplace pas un corpus réel DSIG annoté (factures scannées, appels d'offres
réels). Le niveau de maturité 85 et plus l'exige.
