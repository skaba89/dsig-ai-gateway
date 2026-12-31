# Authentification des serveurs MCP DSIG

Préférer `stdio` : aucun port, aucun jeton. Un serveur HTTP n'est accepté que s'il respecte tout ce qui suit.

| Règle | Refus |
|---|---|
| Jeton dans l'en-tête `Authorization`, jamais dans l'URL | 400 |
| Jeton présent, signé, non expiré, durée d'une heure au plus | 401 avec `WWW-Authenticate` |
| Émetteur et audience exacts : jamais un jeton prévu pour un autre service | 401 |
| Portée exigée par outil ; l'écriture a sa propre portée | 403 |
| Outil ou méthode MCP non déclaré | 403 |
| Méthode HTTP autre que POST, GET ou DELETE | 405 |
| En-tête `Origin` absent ou autorisé | 403 |
| Un seul message par requête, taille limitée | 400 ou 413 |
| Requêtes limitées par compte, échecs limités par adresse | 429 avec `Retry-After` |
| Session liée à l'utilisateur authentifié | 404 |

`devsec/mcp_auth.py` applique ces règles. Il ne vérifie pas lui-même les signatures : le serveur fournit la fonction de
vérification de son fournisseur d'identité. Les refus ne citent jamais le jeton. Le serveur doit
traiter le message rendu par le garde, jamais le corps brut reçu.

**Aucun serveur DSIG n'utilise encore ce garde.** Il est testé avec un vrai serveur HTTP sur la boucle locale et des
jetons synthétiques. L'intégrer à un projet demande une PR séparée, TLS et un fournisseur d'identité.

Derrière un reverse proxy, toutes les requêtes ont la même adresse : transmettre l'adresse réelle, établie par le proxy.
