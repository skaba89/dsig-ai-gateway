# Essai E03 : GSP vers Kora

**Essai jetable. Ne jamais fusionner.** Données, comptes et clés fictifs. Aucun lien avec une démo ou une production.

| Fichier | Rôle |
|---|---|
| `contrat.py` | Contrat d'événement v1 : champs fermés, montant GNF en texte entier |
| `gsp.py` | Faux GSP : opération et événement écrits dans la même transaction, reprises, lettres mortes |
| `recepteur.py` | Faux récepteur : clé, établissement, doublons, ordre, lot signé, brouillons |
| `test_scenarios.py` | Scénarios S1 à S16 sur PostgreSQL |
| `sabotages.py` | Contre-épreuve : chaque protection retirée doit être détectée |

Deux bases et deux rôles PostgreSQL distincts : aucun côté ne peut lire la base de l'autre.

**Réel :** le précontrôle d'import de Kora (`validate_import`), lu dans `kora-finance` à un SHA figé.
**Simulé :** le transport (appel direct d'un texte JSON, sans réseau), la confirmation et les brouillons de Kora, les écrans.
**Non prouvé :** les comptes et la date comptable, à valider par un expert-comptable ; le branchement dans GSP et Kora.
