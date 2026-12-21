# Recette des huit applications

Base eca39c2. Le transport simulé du SDK couvre activation, panne et reprise. Le nouveau test
paramétré sur le catalogue vérifie les frontières des résultats documentaires hors ligne.
Aucune application externe contactée.

| Application | Scénario métier à exécuter en DEMO | Couverture locale | E2E |
|---|---|---|---|
| Gestion Scolaire Pro | Frais en GNF, navigation et FAQ selon droits | PARTIAL | NOT_EXECUTED |
| MineFleet 360 | Anomalie puis fiche maintenance | PARTIAL | NOT_EXECUTED |
| MakitiPlus | Stock, vente, marge et coût moyen pondéré | PARTIAL | NOT_EXECUTED |
| Kora Finance | Justification documentaire d'un écart | PARTIAL | NOT_EXECUTED |
| Guinea Tender IA | Extraire les délais avec références | PARTIAL | NOT_EXECUTED |
| GuineaCare Hospital Suite | Procédure administrative hors clinique | PARTIAL | NOT_EXECUTED |
| Rights360 Africa | Recherche de droits et refus hors périmètre | PARTIAL | NOT_EXECUTED |
| Agri360 Africa | Analyse des rendements synthétiques | PARTIAL | NOT_EXECUTED |

Pour chaque ligne, vérifier en REC le contrat SDK/API, 401 et 403, deux tenants, les quotas,
le délai d'attente, le repli hors ligne, l'annulation SSE si disponible et la corrélation sans contenu.
Pour GSP, vérifier aussi le BQE et les droits par élève dans le backend. Le registre local de deux
factures fictives délègue le calcul à school_balance. Les permissions fournies au test sont simulées.

Exécuter depuis la racine avec les dépendances de développement.

```sh
python -m pytest -q tests/test_v77_business.py tests/sdk/test_v76_matrix.py tests/unit/test_school_balance.py
```

Pour la mesure RAG, fournir à evaluate les annotations indépendantes et les résultats dédupliqués
par document et révision. Moyenner les rappels et rangs réciproques sur les questions avec preuve,
les refus sur les autres. Une fuite invalide la mesure. La précision des identifiants cités
ne mesure pas la fidélité textuelle, qui exige une relecture. Corpus indépendant et exécution
BGE-M3/pgvector restent NOT_EXECUTED.
