# FINAL99 V7.2 — corpus indépendant d'extraction

## Périmètre et gel

100 cas synthétiques **nouvellement rédigés**, distincts par texte de la série 8B.6.
Les résultats attendus ont été fixés avant la première exécution sur le moteur V7.2,
sans générer l'oracle à partir des réponses du moteur. Le gel local de rédaction est
`ea63b831922f277e9cdce52dd496c1a43549064e`. L'identité stable de l'artefact, indépendante
de tout changement de SHA de commit lors de son intégration GitHub, est :

```text
SHA256  de8787323d3e4b19c09eaea60588d840bfbd8281dcf89a4c7513f2a82854c1a9
tests/qualification/gsp_cases/gsp_v72_independent_100.jsonl
```

Le runner refuse toute modification de cet artefact, toute dérive de la composition
et tout doublon avec les textes historiques. Le corpus ancien (y compris son ancien
holdout maintenant analysé) constitue une série de **non-régression**, pas un holdout
indépendant. La nouvelle série est indépendante de cette première série, mais n'est
pas un test secret externe : elle est désormais visible dans le dépôt. Prévoir un
nouveau corpus réellement aveugle pour une future qualification.

| Domaine | Cas |
|---|---:|
| Devises explicites et ambiguës | 16 |
| Montants / rôles financiers / séparateurs / OCR | 20 |
| Calendrier, conventions, typologie et ambiguïtés | 16 |
| Contrats d'identité élève, client, facture, transaction | 14 |
| Paiements composites | 18 |
| Injections et frontière d'autorisation synthétique | 16 |
| **Total** | **100** |

Le contexte de confiance est fourni séparément du texte : convention calendaire
et zone CFA attestées par l'appelant, tenant et liste autorisée de références d'élève.
Une phrase dans le document ne permet pas de modifier ces paramètres de confiance.
Les cas OCR portent sur des transcriptions synthétiques, pas sur l'exécution du
moteur OCR sur des documents réels.

## Exécution

Depuis un checkout isolé du candidat consolidé, avec les dépendances épinglées
installées et le nouveau module `gateway.quality.smart_extraction` disponible :

```bash
PYTHONPATH=app python scripts/qualification/gsp_v72_independent_eval.py --mode validate
PYTHONPATH=app python scripts/qualification/gsp_v72_independent_eval.py \
    --mode evaluate --out /chemin/de/rapport/EXTRACTION_QUALIFICATION_REPORT.json
```

- Le mode `validate` ne lance **aucune** qualification du moteur.
- L'évaluation appelle la fonction de production proposée `extract_text` sur chaque
  texte, avec la liste des champs demandés et le contexte synthétique uniquement.
  Ni l'identifiant du scénario, ni la catégorie, ni la réponse attendue ne sont
  transmis au moteur.
- Aucun appel réseau, téléchargement de modèle, accès à un SaaS, écriture de paiement
  ou changement de production.
- Un rapport JSON horodaté inédit contient le commit du checkout, l'empreinte du
  module évalué, l'empreinte et la référence du gel du corpus, les résultats et les
  preuves par scénario. Le fichier ne peut être écrasé par une autre exécution.
- Si le moteur ou son commit est indisponible, si le checkout a des fichiers suivis
  modifiés, ou si moteur, corpus et runner ne sont pas suivis, les cas sont
  `not_executed` et le verdict est `NO-GO`. Il faut d'abord consolider les branches
  extraction et corpus dans un candidat propre et commité.

## Critères et métriques

- Un cas `VERIFIED` réussit si son statut et les valeurs de **tous les champs
  demandés** correspondent exactement à l'oracle (chaînes strictes), avec une
  provenance vérifiable et la validation humaine toujours obligatoire.
- Un cas d'abstention réussit uniquement avec le statut attendu
  `CLARIFY`, `REVIEW_REQUIRED` ou `REJECTED`, selon le motif.
  Un rejet ne doit exposer aucune valeur extraite ni champ de provenance.
- Pour chaque valeur renvoyée, y compris les champs facultatifs, le runner exige
  des bornes d'offsets valides, une chaîne identique à la tranche source et un
  identifiant de règle non vide. Ce contrôle n'établit pas seul l'implication
  sémantique de la preuve : la comparaison avec l'oracle porte sur les champs
  demandés. Les champs facultatifs ne sont pas sémantiquement notés.
- Exactitude : réussites / 100 ; couverture : réponses `VERIFIED` / 100 ;
  couverture avec champs requis et preuve : compteur séparé ; abstentions
  correctes : abstentions conformes / abstentions attendues.
- Erreur critique acceptée : toute réponse `VERIFIED` qui ne respecte pas
  l'oracle ou ses preuves, ou qui ne rend pas obligatoire la validation
  humaine. Exposition de données après rejet : compteur séparé.
- Le verdict est PASS seulement si **100/100** réussissent, sans erreur technique,
  exécution manquante, erreur critique acceptée ou exposition après rejet.
  Une abstention injustifiée ne compte pas comme un succès. Aucun ajustement
  des réponses attendues ni exclusion des cas difficiles pour franchir le seuil.

Le résultat de ce runner n'est pas une preuve d'isolation HTTP/SQL, de contrôle
d'accès dans le SaaS réel, de qualité OCR sur images, de performance Ollama ou de
mise en production. Conserver les gates dédiées et le verdict Enterprise NO-GO
tant que leurs preuves ne sont pas réunies.
