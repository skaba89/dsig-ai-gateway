# Protection des données personnelles — dossier de préparation (V13)

> **Statut : document de travail technique, pas un avis juridique ni une
> certification.** Il doit être revu par le juriste ou le DPO de DSIG. Les
> références légales sont à vérifier par eux.

## Cadre à confirmer par un juriste

| Texte | Pertinence présumée |
|---|---|
| Loi guinéenne L/2016/037/AN relative à la cybersécurité et à la protection des données à caractère personnel | traitements opérés en Guinée par DSIG et ses clients |
| RGPD (UE) 2016/679 | si des personnes situées dans l'UE sont concernées ou si un client l'impose contractuellement |
| Textes sectoriels (santé, éducation, finance) | GuineaCare (santé), Gestion Scolaire Pro (mineurs), Kora Finance |

## Rôles

La Gateway traite les données **pour le compte** des applications DSIG et de
leurs clients : DSIG est *sous-traitant* (ou responsable conjoint, selon le
contrat) ; chaque client SaaS est *responsable de traitement* de ses données.
Un contrat de sous-traitance précise instructions, sécurité, durées et sort des
données en fin de contrat.

## Registre des traitements de la Gateway (modèle)

| Traitement | Données | Finalité | Base légale (à valider) | Durée | Mesures |
|---|---|---|---|---|---|
| Inférence (`/v1/chat`) | texte soumis par l'application | génération de réponse | contrat client | **aucune conservation** du prompt ni de la réponse | journaux sans contenu ; `Cache-Control: no-store` |
| Extraction / OCR | documents téléversés | extraction de texte | contrat client | pas de stockage (synchrone) | isolation processus, limites de taille |
| RAG | documents + fragments + vecteurs | recherche documentaire citée | contrat client | `RETENTION_DOCUMENTS_DAYS` (défaut 365 j) | RLS par tenant, effacement par tenant |
| Travaux asynchrones | charge utile du travail | OCR, ML | contrat client | `RETENTION_JOBS_DAYS` (défaut 30 j après fin) | RLS, file isolée par tenant |
| Usage / facturation | tenant, application, compteurs, tokens, modèle | facturation, quotas | contrat | `RETENTION_USAGE_DAYS` (défaut 400 j) | aucune donnée de contenu |
| Audit | acteur, action, cible, identifiant de requête | sécurité, preuve | intérêt légitime / obligation | conservé (append-only) | immuable, RLS |
| Journaux applicatifs | méthode, route, statut, durée, tenant | exploitation | intérêt légitime | rotation Docker | jamais de contenu ni de clé |

## Mesures techniques existantes (vérifiables dans le dépôt)

- Isolation multi-tenant en base (RLS forcée, rôle applicatif sans BYPASSRLS) — tests V03.
- Aucune journalisation du contenu des requêtes, ni des clés — tests de sécurité.
- Clés d'API hachées (SHA-256), rotation avec période de grâce, révocation sans redémarrage.
- Rétention et effacement par tenant (fonctions réservées au propriétaire de la base).
- Inférence 100 % locale : aucune donnée n'est envoyée à un fournisseur d'IA externe.
- Sauvegardes à chiffrer avant tout export (V18).

## Applications à données sensibles

| Application | Données | Statut |
|---|---|---|
| GuineaCare | santé | **données synthétiques uniquement** jusqu'à AIPD validée et hébergement conforme |
| Gestion Scolaire Pro | mineurs | **données synthétiques uniquement** jusqu'à AIPD validée |
| Kora Finance | financières | pilote possible après AIPD allégée et contrat de sous-traitance |

Modèle d'analyse d'impact : [DPIA-TEMPLATE.md](DPIA-TEMPLATE.md). Durées : [RETENTION.md](RETENTION.md).
