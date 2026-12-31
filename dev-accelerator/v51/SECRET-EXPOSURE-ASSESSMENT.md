# Secrets à portée d'un paquet malveillant

`incidents assess` dit quelles **catégories** de secrets existent sur le compte. Il teste la présence des emplacements,
n'ouvre aucun fichier et ne cite aucune valeur, ni nom de clé, ni nom de variable.

Ordre de renouvellement si l'exécution est confirmée. Toujours depuis un poste sain :

| Ordre | Catégorie | Action |
|---|---|---|
| 1 | Portefeuilles | déplacer les fonds vers un portefeuille créé ailleurs |
| 2 | Forge Git | révoquer les jetons, relire les accès et commits récents |
| 3 | Cloud | désactiver les clés, relire le journal du fournisseur |
| 4 | Publication PyPI, npm | révoquer, vérifier les versions publiées |
| 5 | SSH | remplacer les clés, retirer les anciennes des serveurs |
| 6 | Conteneurs, assistants, navigateur | révoquer les accès, fermer les sessions |
| 7 | `.env` et variables d'environnement | renouveler chaque valeur lisible par le compte |

PRESENT veut dire « à portée », pas « volé ». NON_LISIBLE se traite comme PRESENT. Aucun renouvellement n'est automatique.

**Résultat de la campagne** : aucun paquet malveillant détecté dans le périmètre lu, donc aucun renouvellement demandé.
