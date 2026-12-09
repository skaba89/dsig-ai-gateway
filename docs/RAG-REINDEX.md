# Réindexation d'un document RAG

L'opérateur peut recalculer les embeddings d'un document prêt à partir de ses fragments persistés. Le profil Enterprise fournit le compte PostgreSQL applicatif et le moteur Ollama local. Les paramètres `EMBED_MODEL`, `EMBED_DIMENSIONS` et, le cas échéant, `EMBED_OLLAMA_NAME` doivent correspondre à la génération déjà indexée.

Exécuter une réindexation à la fois, pendant une fenêtre compatible avec la charge du moteur d'inférence. La commande utilise la configuration du service Gateway et nécessite un accès opérateur à ce service.

```bash
docker compose -p dsig-ai-gateway -f compose.yaml -f compose.enterprise.yaml \
  exec -T gateway python -m gateway.rag.reindex \
  --tenant <slug-tenant> --document <uuid-document> --actor <identifiant-operateur>
```

Le calcul s'effectue par lots de 16, avec un plafond de 1 024 fragments par exécution. PostgreSQL conserve les vecteurs en place pendant le calcul. La transaction de remplacement contrôle le tenant et l'état des fragments, conserve les identifiants de citations, les pages, le texte et les horodatages, puis inscrit une trace `document.reindex` dans le journal d'audit.

La commande retourne un JSON contenant le nombre de fragments et l'identifiant de corrélation. `document_not_found` s'applique à un document absent ou appartenant à un autre tenant. `document_changed_retry` permet de réessayer après une modification concurrente. Lorsqu'Ollama échoue ou qu'un vecteur est invalide, les anciens vecteurs restent utilisables. Une réexécution réussie recalcule et remplace les mêmes fragments et inscrit une nouvelle trace opérateur.

Le transfert vers une nouvelle génération d'embeddings, le changement de découpage et la réindexation de plusieurs documents restent des opérations distinctes. La commande travaille avec les fragments persistés du modèle courant.
