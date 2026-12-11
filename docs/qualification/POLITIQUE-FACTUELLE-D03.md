# Réponses factuelles et capacités limitées

Proposition soumise à DSIG Consulting pour décision avant toute activation métier.
Qwen3 1.7B autonome conserve le verdict **PARTIAL**. Le rehearsal du
11 décembre 2026 a mesuré **14/16** à la tête
`76e4c129c49e478c1c052075c9d2e37fa511ff87`. Les deux essais du cas
`capitale` ont rendu « Bouaké », malgré une demande de réponse en un seul mot.
Le cas `oui_non` a réussi ses deux essais. Ce contraste limite la conclusion à
la capacité de rappeler le fait testé sans document. Le rapport historique conserve
les 16 réponses, le pic Ollama de 1 762,3 Mio sous 2 048 Mio et zéro OOM rapporté.
[Rehearsal GitHub 48801989106](https://github.com/skaba89/dsig-ai-gateway/actions/runs/48801989106)

| Capacité | Observation historique | Usage soumis à DSIG |
|---|---|---|
| Extraction | 4/4 en autonomie sur des phrases fournies | Candidat limité au texte fourni. Validation Business Quality des dates et montants critiques. |
| Classification | 2/2 sur un exemple de sentiment répété | Catégories fermées, possibilité d’abstention et contrôle humain avant effet métier. |
| Traduction | 2/2 sur un mot répété | Assistance sur texte fourni et validation humaine pour tout document engageant. |
| Rédaction assistée | Absente du banc autonome | Brouillon soumis à validation, à qualifier séparément. Toute affirmation factuelle suit le parcours documentaire. |
| Réponses factuelles autonomes | 2/4 sur deux questions répétées | Aucun usage autonome pour établir ou présenter un fait. |
| Réponses RAG | 6/6 citées sur un corpus synthétique historique | Uniquement via le parcours documentaire ci-dessous. Qualification dédiée par corpus, tenant et usage. |
| Refus hors corpus | 4/4 sur le même corpus RAG | Refus explicite quand les sources manquent, se contredisent ou échouent aux contrôles. |

Le reste du total autonome correspond à l’arithmétique, 4/4 sur deux
calculs répétés. Les calculs financiers relèvent des contrôles déterministes de
l’application. Les dénominateurs du RAG proviennent d’une campagne distincte.
[Historique du banc RAG](../RAG-EVAL.md)

## Parcours documentaire proposé

1. L’application sélectionne un usage déclaré et un corpus documentaire autorisé
   pour le tenant et le dossier. Elle utilise `POST /v1/rag/query` avec le scope
   `rag:read` pour une question factuelle, y compris lorsqu’elle est formulée
   pendant la rédaction d’un courrier. Le contexte autorisé vient des pièces
   versionnées du tenant. La connaissance autonome du modèle ne sert jamais de
   source ni de repli.
2. L’application n’affiche une réponse factuelle que si
   `insufficient_information` vaut explicitement `false`, `grounded` vaut
   explicitement `true` et les citations identifient les sources accessibles
   qui étayent les affirmations. Elle présente l’extrait source et la page
   lorsque le document est paginé. Le contrôle automatique de la Gateway couvre
   la forme des références et certains nombres. Un humain confirme le sens du
   texte et les valeurs critiques avant tout engagement métier.
3. En l’absence de preuves suffisantes, l’application signale l’information
   indisponible et propose la consultation des pièces autorisées ou l’envoi à
   un validateur. Ce traitement s’applique aux réponses `grounded=false`,
   absentes ou nulles, aux citations absentes ou invérifiables, aux pièces
   contradictoires et à l’indisponibilité de la Gateway.
4. Le dossier de qualification enregistre la version du corpus, les références
   des documents, le SHA, le digest de l’image, la version de prompt et le
   verdict. L’activation exige une décision DSIG par usage. Le rehearsal
   autonome conserve ses cas, son seuil intégral et son verdict propre.
