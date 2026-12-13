# Intégration DSIG AI Gateway

Les produits doivent appeler la passerelle avec le SDK de production `dsig_gateway` de ce dépôt (`sdk/python/dsig_gateway`, version 0.5.0). La clé reste dans le backend.

`dsig_industrialisation.gateway.GatewayAdapter` reproduit le contrat de reprise pour les tests locaux, avec un transport injecté :

- un délai de lecture sur `/v1/chat` n'est pas rejoué ;
- `429 quota_exceeded` n'est pas rejoué ;
- un appel idempotent (`/v1/rag/query`) peut être rejoué une fois sur HTTP 503 ;
- trois échecs consécutifs ouvrent le coupe-circuit.

Aucune API payante n'est appelée. Ollama n'est pas démarré. Les tests n'ouvrent aucune socket.

Le RAG, l'extraction, la traçabilité et la validation humaine restent ceux de la passerelle. Cet adaptateur ne les réimplémente pas.
