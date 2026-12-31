# V4.9 : limites de ressources MCP

Trois composants de V4.9, réunis dans [`mcp_limits.py`](../devsec/mcp_limits.py) : limite des lots JSON-RPC, protection
des ressources, tests de disponibilité. Bibliothèque pour les **futurs** serveurs MCP HTTP internes : le dépôt n'en
déclare aucun aujourd'hui, et rien n'est branché.

```python
application = Protect(serveur.streamable_http_app(), Limits(), identity=compte_verifie)
```

| Limite | Défaut | Réponse |
|---|---|---|
| taille du corps, contrôlée pendant la réception | 1 000 000 octets | 413 |
| durée de réception du corps | 10 s | 408 |
| lot JSON-RPC | refusé ; 100 messages au plus si activé | 400 |
| imbrication du JSON | 64 niveaux | 400 |
| corps compressé | refusé | 415 |
| appels simultanés, par client et en tout | 4 et 16 | 429, 503 |
| flux GET ouverts, par client et en tout | 8 et 32 | 429, 503 |
| durée d'un appel | 60 s | 504, ou connexion coupée |
| taille d'une réponse, hors flux GET | 4 000 000 octets | 500, ou connexion coupée |

Le plafond de 100 messages est celui du correctif de
[GHSA-f897-62hf-6gxq](https://github.com/modelcontextprotocol/typescript-sdk/security/advisories/GHSA-f897-62hf-6gxq).

## Disponibilité

`test_devsec_mcp_limits.py` lance un vrai serveur du SDK Python `mcp` 2.4.1 sur la boucle locale et vérifie qu'un autre
client obtient sa réponse en moins de deux secondes pendant ou après chaque abus : corps géants, corps lents, lots,
appels simultanés, réponses géantes, appels trop longs, coupures brutales. Un témoin sans enveloppe attend toujours un
corps lent après le délai. Ces essais tournent dans le travail « laboratoire » de la CI ; ailleurs, sans SDK, ils sont
ignorés et seul le contrat ASGI est vérifié.

## Limites

- **N'authentifie personne.** Elle se place devant la garde d'autorisation V5.1, qui reste nécessaire.
- Derrière un mandataire, tous les clients ont la même adresse : fournir `identity`.
- Les compteurs sont propres à un processus.
- Un appel trop long est abandonné pour le client, mais **l'outil peut continuer** dans le SDK. Une commande externe
  doit passer par [`process_guard.py`](../process_guard.py).
- La réception lente des en-têtes et le nombre de connexions relèvent du serveur HTTP ou du mandataire.
- Non essayé avec Claude Code, Codex ou Cursor, ni avec un serveur TypeScript.

## Reste de V4.9

Facturation SaaS : absente, elle attend les règles métier. Détecteur de ruptures de compatibilité et garde commune
d'approbation humaine : partiels.
