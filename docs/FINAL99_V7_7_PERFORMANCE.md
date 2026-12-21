# Enveloppe CPU Contabo

Observation initiale sous dsig-dev sur dsig-ai-node-01, 8 CPU, MemAvailable 22 987 532 Kio, 261 Gio libres, charge 1 min 1,54. Docker inaccessible. Ce relevé ne prouve ni disponibilité des modèles ni santé de la production.

| Modèle | Épreuve | Mesure V7.7 |
|---|---|---|
| qwen3:0.6b | génération | NOT_EXECUTED |
| qwen3:1.7b | génération | NOT_EXECUTED |
| qwen3:4b | génération | NOT_EXECUTED |
| qwen3:8b | génération | NOT_EXECUTED |
| gsp-qwen3:1.7b | génération et GSP | NOT_EXECUTED |
| bge-m3 | embeddings et classement | NOT_EXECUTED |

Exécuter en série, froid puis chaud, puis 1/2/4/8 seulement après vérification de la capacité. Distinguer TTFT du premier contenu SSE, latence totale P50/P95/P99, tokens/s individuels et somme des tokens sur durée murale. Mesurer pics mémoire, CPU, files, annulations, erreurs et OOM. Pour BGE, vérifier dimension, débit, Recall@3/5 et MRR indépendamment. Aucun seuil de performance accepté à ce jour.

Arrêter sous 12 Gio disponibles ou 20 Gio libres, à partir de 7 de charge moyenne sur une minute, à la première hausse des sorties swap ou au changement de santé. La charge moyenne reste un indicateur indirect. Aucun réglage threads/contexte/keep-alive appliqué.

## Contrôle des preuves par tentative

Quand V7 annonce le succès de multimodel, le rapport V7.7 vérifie aussi le fichier MULTIMODEL_BENCHMARK.json de cette exécution. Une preuve absente, périmée, incomplète ou liée à un autre commit bloque les contrôles demandés. Conserver le JSON de la tentative avec son empreinte du benchmark, celle du corpus historique et les six empreintes des modèles.

Pour chaque générateur, lire les trois groupes dans l'ordre froid à 1, chaud à 1 puis chaud à 2. Le nombre d'observations figure dans completed. Les percentiles restent descriptifs avec si peu de répétitions. Les charges 4 et 8 ne sont pas exécutées par ce protocole. Les cent questions connues mesurent une régression fonctionnelle. Une exécution technique complète peut contenir des réponses incorrectes.

Pour BGE-M3, distinguer la réussite technique du verdict semantic_gate. Le débit à chaud porte sur les embeddings du lot, sans insertion pgvector. Sur cinq documents, le rappel à cinq ne discrimine pas les modèles. La recette RAG indépendante reste obligatoire.

Le rapport ne recopie ni les cas individuels, ni les réponses, ni les identifiants Docker. Une tentative en échec nécessite une inspection des preuves privées sur l'hôte. Le verdict CAP 85 reste NO-GO.
