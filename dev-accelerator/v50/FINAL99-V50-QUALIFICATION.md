# Qualification et décisions V5.0

Code testé : `14cb67b`, fusionné dans `main` à `dacb8c1` avec un contenu identique. Preuves :
[TEST-EVIDENCE-V50.json](TEST-EVIDENCE-V50.json).

**Score : 75 sur 100.** FINAL99 n'est pas atteint.

## Mesures

| Mesure | Résultat |
|---|---|
| CI des huit PR | 23 contrôles sur 23 verts pour chacune |
| CI de `main` après fusion | verte |
| Tests du module | 369 sous Linux, 1 ignoré (Authenticode, réservé à Windows et exécuté là-bas) |
| Python | 3.10 à 3.14, Linux et Windows Server 2025 |
| 60 familles, Linux | 59 PASS, 1 NOT_TESTED |
| 60 familles, Windows | 59 PASS, 1 NOT_TESTED |
| Famille non validée | T50 : les trois assistants réels. Cursor est absent partout, d'où BLOCKED sur le serveur |
| Couverture des nouveaux modules | 98 à 100 %, lignes et branches cumulées ; seuils de 95 % et 90 % respectés |
| Corpus financier | 26 sur 26 |

T06, T10, T17, T18 et T19 reposent sur une simulation.

## Relecture

Une relecture adverse, faite par un second agent sans accès au raisonnement de l'auteur, a trouvé 20 défauts
reproductibles, dont trois bloquants. Une seconde passe a trouvé des contournements de certains correctifs. Les défauts
des deux passes sont corrigés dans `14cb67b`, sauf les limites ci-dessous.

Une troisième passe, faite par une autre session, a relu ces correctifs et trouvé d'autres défauts importants, **encore
présents dans `main` tant que #267 n'est pas fusionnée** :

- `bash -c "$(curl …)"` et les formes voisines ne sont pas détectées ;
- les `CLAUDE.md` de sous-dossier, les sous-agents, les commandes et les fichiers joints aux skills échappent à la garde
  des mémoires ;
- une dépendance de skill déclarée sans version est acceptée ;
- un montant à l'exposant extrême devient zéro sans erreur, et un identifiant suivi d'un espace peut être compté deux
  fois.

Les corrections de #267 ont été relues par l'auteur du code d'origine, sans défaut bloquant. **Aucune personne n'a relu
le code.**

Limites connues et acceptées :

- Un audit de session ne suit pas les `cd` et ne reconnaît pas un chemin interdit écrit avec un motif (`sec*`, `{a,b}`).
- Un contenu téléchargé dans un fichier ou une variable, puis exécuté par une seconde commande, n'est pas signalé.
- Une instruction qui cite un début de clé PEM sans sa fin bloque les modifications situées après elle.
- La lecture statique d'un skill ne voit pas un code volontairement masqué.

## Score par chantier

70 : testé en CI. 85 : qualifié dans l'environnement cible. 95 : relu par une personne indépendante.

| Chantier | Poids | Avant | Après | Ce qui manque |
|---|---|---|---|---|
| Signatures et mises à jour | 20 | 0 | 80 | poste Windows 11 réel, première version approuvée |
| Registre des clés | 20 | 0 | 80 | première clé approuvée par une personne |
| Audit des sessions | 15 | 0 | 75 | Cursor |
| Garde des mémoires | 15 | 0 | 70 | usage réel sur un projet |
| Porte des skills | 15 | 50 | 70 | premier skill qualifié |
| Rapprochement financier | 15 | 0 | 70 | validation métier, données d'une application |
| **Total** | 100 | **8** | **75** | |

Ces notes sont une estimation de l'auteur d'après l'échelle ci-dessus, pas une mesure.

## Décisions

| Sujet | Décision |
|---|---|
| Update Signature Guard | GO pour les développeurs |
| Compromised Key Registry | GO ; aucune clé n'est approuvée à ce jour |
| CVE-2026-161333 | **NO-GO pour MCPHub Desktop**, sans correctif ; postes Windows à vérifier |
| Agent Session Audit | GO, après #267, pour Claude Code et Codex, NO-GO pour Cursor |
| Memory Change Guard | GO à l'essai sur un projet, après #267 |
| Skill Review Evidence Gate | GO, après #267 ; elle refuse tous les skills tant qu'aucun n'est approuvé |
| Financial Reconciliation QA | GO pour les tests, **NO-GO dans une application** |
| Montants GNF | GO technique, règles d'arrondi à valider |
| Compatibilité Claude Code, Codex | GO sous Linux |
| Compatibilité Cursor | NO-GO, non testée |
| Windows | GO en CI, poste réel à essayer |
| Linux | GO |
| Non-régression V4.8 | GO, CI réparée par #258 |
| V4.9 | NO-GO : campagne jamais réalisée |
| PR | fusionnées dans `main` par le propriétaire du dépôt |
| Intégration dans les projets DSIG | NO-GO sans campagne séparée |
| Production OVH | NO-GO |
| Production Contabo | NO-GO |

## Actions restantes

1. Lancer `updates detect` sur chaque poste Windows ([guide](WINDOWS-POWERSHELL51-GUIDE.md)).
2. Relire et approuver, ou refuser, les premières clés et les premiers skills.
3. Faire valider les quatre points du [rapport financier](FINANCIAL-QA-REPORT.md) par un responsable métier.
4. Relire et fusionner #267, puis #268 (avis GHSA-f897-62hf-6gxq).
5. Actions GitHub désignées par empreinte : #268 pour le Dev Accelerator, #269 pour les autres workflows. Il reste les
   images Docker, et le sort du reste de V4.9 à décider.
6. Essayer Cursor, ou le retirer du périmètre.
