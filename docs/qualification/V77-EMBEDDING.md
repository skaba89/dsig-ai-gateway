# BGE-M3 et classement synthétique

Le scénario multimodel utilise cinq questions françaises et cinq documents, avec un document pertinent par question. Chaque lot comprend dix textes. Les répétitions ne constituent pas des observations indépendantes. Les indicateurs incluent le lot froid et les lots chauds sauf pour le débit.

- Le MRR est la moyenne des inverses des rangs pertinents. Le Recall@K compte la fraction des questions dont le document pertinent figure parmi les K premiers.
- En cas d’égalité exacte du score cosinus, le document pertinent prend la dernière place du groupe. Le compteur tied_queries inclut chaque répétition. Le vainqueur historique conserve son départage par ordre du corpus pour assurer la comparabilité.
- Recall@5 vaut mécaniquement 1 sur ce corpus complet. Utiliser Recall@1 et Recall@3 pour suivre les régressions.
- warm_embeddings_per_s divise le nombre de textes chauds par la durée cumulée des appels et de la normalisation. Il reste nul au sens JSON en l’absence de durée exploitable.

Ces mesures ne qualifient ni le débit d’indexation pgvector ni la pertinence multilingue. Les deux nécessitent des essais séparés sur corpus indépendant approuvé. Qualification Contabo en attente.
