# Enterprise FINAL99 V7.2 — GO / NO-GO

**NO-GO pour production.** Cette branche apporte le protocole et le lanceur
de qualification. Elle ne contient pas de résultats inventés et ne déclenche
aucun déploiement.

| Contrôle | Acceptation |
|---|---|
| Ruff, SAST, unitaires, SDK Python, OpenAPI et types SDK | PASS sur SHA exact |
| CI complète (dont SDK TS, image scan, ML, supply chain) | Vérification GitHub, hors script |
| Intégrations avec services réels | 0 skip, 0 échec, 0 erreur |
| Régression GSP historique | 100/100, corpus d'origine inchangé |
| Nouveau corpus | 100/100 cible, 0 erreur financière critique, 0 fuite |
| IA brute | Baseline distincte, aucun usage sans validation |
| Performance HTTP, multi-modèles | Mesures isolées, aucun OOM, réserve suffisante |
| BGE-M3 / RAG | Empreinte du modèle, embeddings réels, recherche française, provenance, isolation tenant et refus des injections ; aucune promotion sans preuves |
| Routage qualifié | Approbation liée au digest, quotas et ressources, refus si preuve absente ou expirée |
| Auth / intégration SaaS GSP | Recette autorisée et preuves réelles, aucune écriture IA |
| Production | Même SHA, IDs, StartedAt, RestartCount, Running/Healthy avant/après |

Le rapport runtime benchmark et le rapport multimodèle ne peuvent être écrits
que par une vraie exécution. La qualification GSP nécessite la recette dédiée ;
les 50 scénarios historiques originaux absents restent NOT_EXECUTED. Une
approbation humaine et tous les contrôles requis sont indispensables avant
fusion ou mise en production. Aucune mise en production n'est autorisée par le
présent document.
