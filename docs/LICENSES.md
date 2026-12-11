# Licences — usage commercial

Les licences Python de l'image sont **vérifiées automatiquement** en CI
(`pip-licenses --fail-on` GPL/AGPL/SSPL/NC). Les licences des modèles et images
ci-dessous sont celles **déclarées par les éditeurs** ; la colonne « Vérifié »
indique si la vérification sur le fichier LICENSE amont a été faite.
**Validation juridique DSIG requise avant commercialisation.**

## Images et services

| Composant | Version figée | Licence | Usage commercial | Vérifié |
|---|---|---|---|---|
| Ollama | `ollama/ollama:0.40.21` | MIT | oui | déclaré |
| PostgreSQL + pgvector | `pgvector/pgvector:1.0.0-pg17` | PostgreSQL License | oui | déclaré |
| Valkey | `valkey/valkey:8.1.12-alpine` | BSD-3-Clause | oui | déclaré |
| Redis ≥ 7.4 | **écarté** | RSALv2 / SSPLv1 / AGPLv3 | contraintes fortes en SaaS | — |
| Tesseract | paquet Debian | Apache-2.0 | oui | déclaré |
| PaddleOCR (optionnel) | — | Apache-2.0 | oui | déclaré |

## Bibliothèques Python

| Paquet | Licence (PyPI) | Remarque |
|---|---|---|
| fastapi, pydantic, alembic, sqlalchemy, pgvector, python-docx, openpyxl | MIT | |
| uvicorn, httpx, pypdf, scikit-learn, statsmodels, numpy | BSD-3-Clause | |
| pytesseract | Apache-2.0 | |
| pypdfium2 | Apache-2.0 / BSD-3-Clause (PDFium) | rendu des PDF scannés ; remplace poppler (GPL) |
| python-multipart | Apache-2.0 | |
| Pillow | MIT-CMU | |
| psycopg 3 | **LGPL-3.0** | toléré : utilisé comme bibliothèque non modifiée |
| PyMuPDF | **AGPL-3.0** | **interdit** (remplacé par pypdf) |
| scipy | BSD-3-Clause | dépendance de scikit-learn/statsmodels ; embarque libgfortran/libquadmath (GPLv3 + **GCC Runtime Library Exception**, usage propriétaire autorisé) ; exclu nommément du contrôle automatique |
| xgboost | Apache-2.0 | |
| lightgbm | MIT (champ PyPI vide, licence MIT dans le dépôt amont) | à confirmer |
| ortools | Apache-2.0 | |

## Dépendances npm (cockpit, SDK TypeScript)

Contrôle bloquant en CI : `scripts/check_npm_licences.py` lit les licences dans les
`package-lock.json` (aucune dépendance supplémentaire).

| Catégorie | Licences acceptées | État au 2026-12-09 |
|---|---|---|
| Livré (navigateur, client) | permissives : MIT, Apache-2.0, BSD, ISC, 0BSD, CC0… | react, react-dom, scheduler : MIT |
| Outil de construction (`dev`) | permissives + **MPL-2.0** (copyleft par fichier ; non livré, non modifié) | lightningcss (MPL-2.0, via Vite) |
| Partout | **refus** : licence absente, GPL/AGPL/LGPL, SSPL, BUSL, non commerciale | aucune |

## Modèles

| Modèle | Usage | Licence déclarée | Statut |
|---|---|---|---|
| `qwen3:4b-q4_K_M` | chat et RAG, modèle principal | Apache-2.0 | retenu le 2026-12-11, digest `2bfd38a7daaf` (16/16 et 6/6). Le tag bibliothèque `qwen3:4b` (`359d7dd4bcda`) est un autre blob et n'est pas le défaut. Hôte ≥ 7 808 Mio, limite Ollama 4 Gio |
| Qwen3 0.6B | opt-in explicite seulement | Apache-2.0 | hors liste blanche par défaut |
| Qwen3 1.7B | ancien défaut | Apache-2.0 | écarté : 14/16 sur le cas factuel autonome, hors liste blanche |
| BGE-M3 | embeddings multilingues (568M) | MIT | V06, à qualifier en RAM |
| multilingual-e5-small / nomic-embed-text | embeddings légers | MIT / Apache-2.0 | alternative V06 |
| Whisper (faster-whisper) | STT | MIT | V08, désactivé |
| Piper TTS | TTS | moteur GPL-3.0 depuis le fork `piper1-gpl` ; **voix sous licences variables** | **à vérifier voix par voix**, désactivé |
| Moondream2 | vision | Apache-2.0 | V09, désactivé |
| Qwen2.5-VL 3B | vision | **Qwen Research License (non commercial)** | **interdit** |
| Qwen2.5-VL 7B | vision | Apache-2.0 | trop lourd pour le VPS actuel |
