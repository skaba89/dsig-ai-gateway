# Qualité financière

**Moteur qualifié sur données inventées seulement. Non validé par un responsable financier, non branché.**

| Contrôle | Résultat |
|---|---|
| Corpus de 26 scénarios, résultats écrits à la main avant l'exécution | 26 sur 26 |
| 150 jeux aléatoires contre un calcul indépendant en entiers | aucune ligne perdue ni comptée deux fois |
| 100 jeux d'ambiguïtés contre une recherche naïve | identiques |
| 300 partages de montants à 18 chiffres | total toujours conservé |
| Même jeu dans un autre ordre, réimport du même fichier | résultat identique |
| Écriture d'une autre organisation | rapport refusé |
| 5 000 lignes contre 5 000, même montant | traité, une seule décision demandée |
| Flottant dans le code du moteur | aucun, vérifié par un test |

Répartition du corpus : Kora Finance 9, Gestion Scolaire Pro 5, MakitiPlus 5, FODIP 3 (propositions), général 4.

## Défauts trouvés et corrigés pendant la campagne

- Un total pouvait dépasser la limite d'un montant et faire échouer un rapport juste.
- Une référence de remplissage (`N/A`) suffisait à rapprocher deux opérations sans lien.
- La clôture de caisse acceptait un mouvement répété ou d'une autre organisation.
- Des frais pouvaient solder un paiement de même référence.
- Un message d'erreur citait la date reçue, donc parfois une donnée personnelle.

## À décider par le métier

1. La règle d'arrondi des taxes et des proratas.
2. La fenêtre de cinq jours entre un relevé et une écriture.
3. Le traitement des frais bancaires oubliés, aujourd'hui « PARTIEL ».
4. Les références de remplissage propres à chaque application.

Les règles réelles de Kora, Gestion Scolaire Pro, MakitiPlus et FODIP n'ont pas été comparées à ce moteur.
