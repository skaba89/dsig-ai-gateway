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

## Reste de V4.9

Facturation SaaS : absente, elle attend les règles métier. Détecteur de ruptures de compatibilité et garde commune
d'approbation humaine : partiels.
