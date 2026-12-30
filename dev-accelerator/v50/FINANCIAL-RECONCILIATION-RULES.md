# Règles de rapprochement

Code : `finance/reconcile.py`. Le moteur compare un relevé (banque, mobile money, caisse) à des écritures. Il **ne
modifie rien** : il rend un rapport.

**Règle centrale : seule une référence commune permet un rapprochement automatique.** Un même montant à la même date
ne donne qu'une proposition. Une référence sans chiffre utile ou de moins
de trois caractères (`N/A`, `VIREMENT`, `0000`) compte comme absente.

| Situation | Résultat | Décision |
|---|---|---|
| même référence, même total, dates proches, un contre un | EXACT | automatique |
| un paiement pour plusieurs écritures, ou l'inverse, même total | UN_A_PLUSIEURS, PLUSIEURS_A_UN | automatique |
| annulation et original de montants opposés | ANNULATION | automatique |
| même référence, mais un côté fait seulement de frais | NATURE_DIFFERENTE | personne |
| plusieurs contre plusieurs, même total | PLUSIEURS_A_PLUSIEURS | personne |
| reçu moins que prévu | PARTIEL, avec le reste | personne |
| reçu plus que prévu, ou en sens inverse | ECART | personne |
| dates éloignées de plus de cinq jours (réglable) | DATE_ELOIGNEE | personne |
| même montant sans référence commune | PROPOSITION ou AMBIGU | personne |
| ligne identique sous un autre identifiant | DOUBLON_SUSPECT, sortie du calcul | personne |
| paiement non confirmé | EN_ATTENTE | personne |
| annulation sans original | ANNULATION_ORPHELINE | personne |
| rien en face | NON_RAPPROCHE | personne |

## Invariants vérifiés à chaque rapport

- Chaque ligne est dans un groupe et un seul : rien de perdu, rien compté deux fois.
- La somme des écarts des groupes égale l'écart total, par devise.
- L'ordre des lignes ne change pas le résultat. Réimporter le même fichier ne change rien ; un même identifiant avec
  un contenu différent est refusé.
- Une seule ligne d'une autre organisation fait refuser tout le rapport.

## IA

Une IA peut proposer un regroupement et l'expliquer. `suggestion_ia` refuse toute transaction inconnue ou déjà
rapprochée, tout montant et toute décision ; le résultat reste « à valider ». Aucun modèle n'est appelé ici.

## Intégrer dans une application

1. Transformer les données en objets `{id, tenant, date, montant, devise, reference, nature, statut, annule}`, montants
   en texte.
2. Le `tenant` vient de la session authentifiée, jamais du fichier. **L'isolation de la base (RLS) et les droits
   restent à la charge de l'application** ; ce moteur n'est qu'une seconde barrière.
3. Comparer d'abord en parallèle, sans remplacer l'existant. Chaque intégration fait l'objet d'une campagne séparée.

Un écart « PARTIEL » négatif peut être une facture à moitié payée ou des frais bancaires oubliés : le moteur ne
tranche pas. Les cas FODIP sont des propositions de tests, pas des règles contractuelles.
