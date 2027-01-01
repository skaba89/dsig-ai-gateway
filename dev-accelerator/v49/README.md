# V4.9 : limites de ressources MCP

Trois composants de V4.9, réunis dans [`mcp_limits.py`](../devsec/mcp_limits.py) : limite des lots JSON-RPC, protection
des ressources, tests de disponibilité. Bibliothèque pour les **futurs** serveurs MCP HTTP internes : le dépôt n'en
déclare aucun aujourd'hui, et rien n'est branché.

```python
application = Protect(serveur.streamable_http_app(), Limits(), identity=compte_verifie)
```

| Limite | Défaut | Réponse |
|---|---|---|
| taille du corps, contrôlée pendant la réception | 1 000 000 octets | 413, ou connexion coupée si l'envoi continue |
| durée de réception du corps | 10 s | 408 |
| lot JSON-RPC | refusé ; 100 messages au plus si activé | 400 |
| imbrication du JSON | 64 niveaux | 400 |
| crochets et accolades ouvrants | 50 000 | 400 |
| corps compressé | refusé | 415 |
| appels simultanés, par client et en tout | 4 et 16 | 429, 503 |
| flux ouverts (GET SSE, `subscriptions/listen`), par client et en tout | 8 et 32 | 429, 503 |
| réceptions en cours, puis messages de contrôle, par client et en tout | 8 et 32 chacun | 429, 503 |
| durée d'un appel | 60 s, hors flux | 504, ou connexion coupée |
| taille d'une réponse, hors flux | 4 000 000 octets | 500, ou connexion coupée |

Annuler un appel, répondre à une demande du serveur ou fermer sa session ne consomme pas de place d'appel : un client qui
a épuisé les siennes peut toujours débloquer ses appels.

Le plafond de 100 messages est celui du correctif de
[GHSA-f897-62hf-6gxq](https://github.com/modelcontextprotocol/typescript-sdk/security/advisories/GHSA-f897-62hf-6gxq).

## Disponibilité

`test_devsec_mcp_limits.py` lance un vrai serveur du SDK Python `mcp` 2.4.1 sur la boucle locale et vérifie qu'un autre
client obtient sa réponse en moins de deux secondes, avec des limites réduites, pendant ou après chaque abus : corps géants, corps lents, lots,
appels simultanés, réponses géantes, appels trop longs, coupures brutales. Un témoin sans enveloppe attend toujours un
corps lent après le délai. Ces essais tournent dans le travail « laboratoire » de la CI ; ailleurs, sans SDK, ils sont
ignorés et seul le contrat ASGI est vérifié.

## Limites

- **N'authentifie personne.** Elle se place devant la garde d'autorisation V5.1, qui reste nécessaire.
- L'adresse du client n'est pas une identité sûre. Derrière un mandataire, elle est commune à tous ; et uvicorn croit par
  défaut l'en-tête `X-Forwarded-For` venu de 127.0.0.1, donc un client local peut en changer. Fournir `identity`, ou
  lancer uvicorn avec `proxy_headers=False`.
- Les compteurs sont propres à un processus.
- Un appel trop long est abandonné pour le client, mais **l'outil peut continuer** dans le SDK. La place reste prise avec
  le protocole 2026-07-28 ; avec une session, elle peut être rendue avant la fin de l'outil. Une commande externe doit
  passer par [`process_guard.py`](../process_guard.py).
- Un message d'un mégaoctet peut occuper le serveur environ 0,1 s le temps de l'analyse.
- La réception lente des en-têtes et le nombre de connexions relèvent du serveur HTTP ou du mandataire.
- Non essayé avec Claude Code, Codex ou Cursor, ni avec un serveur TypeScript.

## Relecture

Un second agent, sans accès au raisonnement de l'auteur, a trouvé douze défauts reproductibles dans la première version,
dont trois graves : annulation impossible quand les places étaient prises, délai contourné par un outil synchrone,
abonnements coupés. Ils sont corrigés et testés, ou décrits ci-dessus. **Aucune personne n'a relu le code.**

## Ruptures de compatibilité

```sh
python3 -B dev-accelerator/dsig.py api breaking --base origin/main
```

Compare [`docs/openapi.json`](../../docs/openapi.json) à une autre révision, celle que les applications clientes utilisent.
Sortie 1 s'il y a une rupture.

| Rupture | À vérifier |
|---|---|
| opération, réponse 2xx ou format retiré | réponse nouvelle, réponse d'erreur retirée |
| champ ou paramètre devenu obligatoire, champ désormais refusé | champ ou paramètre désormais ignoré |
| type changé, valeurs acceptées réduites, limite plus stricte | valeurs rendues élargies, valeur par défaut, motif ou format modifié |
| champ retiré d'une réponse ou qui peut désormais manquer | authentification modifiée, construction non analysée |

Rejoué sur les quinze changements du contrat depuis décembre 2026. L'outil ne voit que ce que le contrat déclare : un calcul
ou un code d'erreur changé sans toucher au contrat lui échappe. La CI générale le lance sur
chaque PR et affiche les ruptures en avertissement, **sans bloquer la fusion** (voir
[`docs/CONTRACTS.md`](../../docs/CONTRACTS.md)).

## Approbation humaine

Une seule règle, `skills.human`, sert désormais à toutes les approbations : clés, mises à jour, skills, mémoires,
quarantaine et registre MCP. Ce dernier acceptait auparavant n'importe quel texte, même « claude ». Un nom d'outil ou
« DSIG » seul est refusé. La règle ne prouve pas l'identité : la preuve reste la revue de la PR par une personne.

## Facturation des abonnements

[`finance/billing.py`](../finance/billing.py) applique les règles choisies par DSIG le 2027-01-01. Il **calcule et propose** :
il n'encaisse, ne rembourse, ne suspend et n'envoie rien. Aucune application ne l'utilise encore.

| Sujet | Règle | Fonction |
|---|---|---|
| forfait | mensuel, payé d'avance le premier du mois | `souscrire`, `renouveler` |
| forfait plus cher | immédiat, différence due pour les jours restants, jour du changement compris | `changer` |
| forfait moins cher | au mois suivant, sans remboursement | `changer` |
| impayé | relances à 3 et 7 jours, suspension à 15 | `situation`, `suspendre` |
| suspendu | plus de facture ; dette réglée, seuls les jours restants du mois de retour sont dus | `reactiver` |
| résiliation | service jusqu'à la fin du mois, sans remboursement ; annulable jusque-là | `resilier`, `reprendre` |
| remboursement | trop-perçu exact, validé par une personne | `corriger`, `rembourser` |
| arrondi | au franc le plus proche, demi-franc au-dessus ; à confirmer par un comptable | |
| TVA | non traitée, en attente du régime et du taux | |

**Pour l'application qui l'utilisera :**

- Enregistrer ensemble l'abonnement rendu et sa facture, avec une référence de facture unique en base. Recalculer une hausse
  un autre jour depuis l'ancien état donnerait une autre facture.
- Donner à `souscrire` le dernier abonnement du client (`precedent`), sinon des jours déjà payés seraient refacturés.
  `souscrire` ne vérifie pas les dettes.
- Chaque jour, appeler `suspendre` **avant** `renouveler`, sinon un mois de suspension serait facturé. Pour rattraper un
  mois oublié, donner à `renouveler` le jour réel d'émission (`emise`).
  Un traitement quotidien manqué peut offrir quelques jours de service avant une suspension.
- Garder dans les tarifs un forfait retiré de la vente tant qu'un client l'utilise.
- Avant un remboursement, regarder `situation` : `rembourser` ne voit que sa facture, pas les autres dettes du client.
- Traiter à la main `anomalies` (argent à récupérer) et `non_affectees` (paiement sans facture reconnue).
- Un même paiement importé sous deux identifiants passe pour un double paiement : la personne qui valide un
  remboursement doit le vérifier sur le relevé. `skills.human` contrôle son nom, pas son identité.
- Après une résiliation, `situation` ne regarde que les factures : la fin du service se lit dans `fin`.

**Choix de l'auteur, à confirmer :**

- le mois est le mois civil, et une souscription en cours de mois paie les jours restants ;
- une facture est due le jour de son émission ;
- une facture payée en partie reste impayée ;
- un paiement rejeté par la banque relance le délai à partir du rejet, avec ses relances ;
- plus cher ou moins cher se juge par rapport au prix payé ce mois-ci ; à prix égal, le changement attend le mois suivant.

Deux relectures par des agents séparés ont reproduit onze défauts, dont trois graves : jours payés deux fois après une
résiliation, suspension immédiate sur une facture émise en retard, mois de suspension facturé quand le seuil tombait un
premier du mois. Ils sont corrigés et testés, ou décrits ci-dessus. **Aucune personne n'a relu le code.**

## Reste de V4.9

Aucun composant à développer. Restent la TVA, les choix à confirmer et la relecture par une personne.
