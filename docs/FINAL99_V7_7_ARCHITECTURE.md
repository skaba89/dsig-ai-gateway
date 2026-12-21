# Architecture et propriété V7.7

Base eca39c2f1899bbda978e2adf1ea0ea70c580dbff. Les PR 196 à 199 apportent les contrôles linguistiques déjà utilisés. Les deux AGENTS.md sont locaux à Cursor et aux adaptateurs de développement.

| Groupe | Propriété exclusive | Dépendances lues |
|---|---|---|
| A 01/02/04/08 | lanceurs V7 et V7.7, v77_cache, v77_report, tests associés, synthèses | TenantCache, match_candidate, V7.6, modèles, observabilité |
| B 03/05/06 | v77_business, test et SAAS_MATRIX | SDK, BQE, droits RAG |
| C 07/09/10 | v77_data, test et DATA | panel linguistique, sauvegarde CI |
| D 11/12 | v77_media, test et MEDIA | contrats multimodaux, Tesseract |

A intègre le test PostgreSQL dans le lanceur commun. Aucun changement de contrat public.
OVH conserve proxy, applications, données et connecteurs. Le tunnel SSH existant rejoint le Gateway Contabo qui applique identité, scopes, quotas et admission avant inférence CPU. Ollama reste privé. Le candidat V7 emploie Docker local, ports de test sur loopback, réseaux dédiés, copies des modèles et volumes temporaires. Aucun changement Compose de production.
