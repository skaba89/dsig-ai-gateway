# Revue documentaire Guinea Tender IA et Kora Finance

Les adaptateurs Python s'exécutent dans le backend du SaaS avec une clé DSIG dédiée au tenant et à l'application. Les deux drapeaux `DSIG_AI_GUINEA_TENDER_IA` et `DSIG_AI_KORA_FINANCE` sont désactivés par défaut. Le backend peut poursuivre la saisie manuelle lorsque l'adaptateur renvoie `ok=False`.

## Guinea Tender IA

Le parcours V25 utilise les scopes `documents:write`, `rag:write` et `rag:read` ainsi que le profil PostgreSQL/pgvector.

1. Appeler `GuineaTenderAI.prepare_dao(tender_id, filename, data)`. Le SDK extrait les pages via `/v1/documents/extract`, relève les exigences explicites puis indexe via `/v1/rag/documents`. Chaque exigence contient son extrait et sa page. Pour un rejeu, fournir le `PreparedTender` enregistré côté serveur pour ce même DAO.
2. Afficher les dates, les exigences et les avertissements d'extraction. Les dates normalisées exigent un format `JJ/MM/AAAA` ou `AAAA-MM-JJ` explicite. Les autres dates restent consultables dans leur extrait pour transcription humaine. L'échéance de dépôt est reconnue pour « Date limite » seul ou suivi de dépôt, remise, soumission ou réception (des offres, plis…), date sur la même ligne ou la suivante ; les autres dates limites (éclaircissements, visite…) ne sont jamais prises pour elle ; sans échéance relevée, l'avertissement `no_deadline_found` impose une saisie humaine. Une puce coupée sur plusieurs lignes est rattachée à son exigence sans fermer la section (un paragraphe collé sans ligne vide à la dernière puce lui est donc aussi rattaché : il reste visible dans l'extrait, à relire) ; une ligne vide suivie de texte, ou un titre non reconnu terminé par « : », ferme la section.
3. Associer aux exigences les pièces du dossier que l'utilisateur peut consulter. Passer ces preuves avec page et extrait à `tender_review.compliance_matrix`. L'état `pending_validation` indique la présence de preuves à contrôler. L'état `missing_evidence` identifie les pièces à compléter.
4. Utiliser `ask_dao` pour interroger le dossier via `/v1/rag/query` ou `draft_proposal` avec `administrative` ou `technical`. Les brouillons exigent des citations paginées issues du DAO préparé et un résultat `grounded=True`. Le validateur compare le texte aux sources dans l'interface du SaaS.
5. Après la décision humaine, appeler `tender_review.approve_proposal` avec l'identité authentifiée du validateur. Le backend conserve le brouillon, les preuves et la décision selon sa politique d'audit.

Les méthodes historiques `index_document` et `ask` gardent leurs noms de collection. La préparation V25 emploie une collection dérivée de l'identifiant exact du dossier. Avec la déduplication V24 par tenant, un fichier déjà indexé peut produire `index_ownership_unconfirmed`. Ce résultat exige un lien dossier-document préalablement enregistré ou une réindexation supervisée dans le profil cible. Le SaaS contrôle l'accès aux identifiants de dossier et aux preuves transmises aux fonctions de revue.

## Kora Finance

Le parcours d'extraction exige `documents:write`. La soumission asynchrone d'anomalies utilise aussi `jobs:write` et `jobs:read` dans le profil Valkey.

1. Appeler `KoraFinanceAI.draft_invoice(filename, data)`, qui utilise `/v1/documents/extract`. Présenter le fournisseur, la référence, la date, la devise et les montants détectés avec les extraits paginés. Afficher les ambiguïtés et les avertissements avant toute approbation.
2. Confirmer le rapprochement du total TTC, du HT et de la taxe. Les montants utilisent `Decimal`. Les libellés attendus comprennent `Total HT`, `Montant TVA` et `Total TTC`, avec devise explicite GNF (ou son abréviation FG), XOF, EUR ou USD. Sont aussi lus : `TVA 18 %` ou `TVA (18%)` (taux dans le libellé), `Facture N° <réf>` sans deux-points, `Date :` comme date de facture, et des centimes nuls en GNF (`,00`). Des centimes non nuls en GNF, des devises mêlées ou deux dates de facture restent signalés (`invalid_*`, `ambiguous_*`). Les formats non reconnus suivent le parcours de saisie métier.
3. Appeler `invoice_review.classify_expense` avec les termes et catégories définis dans Kora. Un résultat ambigu est soumis au comptable. Interroger les empreintes des factures du tenant avant de proposer puis avant de valider. Un doublon potentiel correspond à la même empreinte du fichier, ou au même triplet fournisseur, référence et devise.
4. Construire une suggestion avec `invoice_review.suggest_posting`, la catégorie et le plan de comptes validés dans Kora. Après revue, appeler `approve_posting` avec l'identité authentifiée du comptable et les empreintes à jour. Le backend enregistre la décision et applique son contrôle d'unicité dans la transaction métier.

La suggestion et la décision sont des objets de revue retournés au backend. Une opération sur le grand livre relève de la procédure comptable et des permissions de Kora.

## Qualification

`python -m pytest -q tests/sdk` exécute les cas déterministes et le contrat du client. Les nouveaux tests SDK emploient un transport simulé. `python -m pytest -m integration -v tests/integration/test_v25_v26_connectors.py` reproduit le DAO PDF scanné et la facture image synthétiques par le client et les routes réelles de la Gateway. Le parcours utilise Tesseract avec les langues française et anglaise, PostgreSQL avec pgvector et Valkey isolés, ainsi qu'un encodeur de test et un moteur de réponse simulé. Les variables de services sont `TEST_OWNER_DATABASE_URL` et `TEST_REDIS_URL`.

Ces tests couvrent les connecteurs du dépôt Gateway. Le pilote reste ouvert pour chacun des deux SaaS, avec ses propres identités, ses contrôles d'accès, son stockage métier et sa validation en bout de bout.
