# Matrice de propriété des fichiers et organisation des lots

Un fichier structurant n'a qu'un propriétaire à la fois. Un lot qui doit
toucher un fichier dont il n'est pas propriétaire ouvre une PR séparée sur la
fondation, fusionnée avant lui.

## Branches

```
main  ← protégée : fusion uniquement par décision DSIG
 └─ integration/v03-v10   ← branche d'intégration contrôlée (CI verte obligatoire)
      ├─ feature/v03-persistence
      ├─ feature/v04-queue-cache
      ├─ feature/v05-document-ocr
      ├─ feature/v06-rag              (dépend de V03 : pgvector)
      ├─ feature/v07-v10-machine-learning
      ├─ feature/v08-v09-multimodal
      └─ feature/security-quality-gates
```

## Propriété

| Chemin | Propriétaire | Remarque |
|---|---|---|
| `app/gateway/contracts/**` | fondation | figé ; modification = PR dédiée |
| `app/gateway/main.py`, `deps.py`, `auth.py`, `config.py`, `limiter.py`, `llm.py` | fondation | les lots ajoutent des routeurs, pas de middleware |
| `app/gateway/db/**`, `app/migrations/**`, `app/alembic.ini` | V03 | seul lot à créer des migrations ; les autres demandent une migration à V03 |
| `app/gateway/queue/**`, `app/worker.py` | V04 | |
| `app/gateway/documents/**`, `app/gateway/routers/documents.py` | V05 | |
| `app/gateway/rag/**`, `app/gateway/routers/rag.py` | V06 | |
| `ml/**` (image séparée) | V07/V10 | dépendances lourdes hors image Ultra-Lite |
| `multimodal/**` | V08/V09 | désactivé par défaut |
| `.github/workflows/**`, `tests/security/**` | sécurité | |
| `compose.yaml` | fondation | Ultra-Lite |
| `compose.enterprise.yaml` | fondation, sections ajoutées par V03/V04 | une section de service par lot |
| `scripts/0*.sh`, `scripts/1*.sh`, `scripts/lib.sh` | fondation | |
| `app/requirements*.txt` | fondation | un lot ajoute ses lignes dans sa PR, conflits résolus à l'intégration |

## Ordre de fusion

1. fondation (contrats, scripts, CI)
2. V03 et V04 en parallèle
3. sécurité (s'appuie sur V03 pour les tests RLS)
4. V05 puis V06
5. V07/V10, puis V08/V09 (désactivés)
