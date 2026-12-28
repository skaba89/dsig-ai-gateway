# Isolation des sessions MCP (P17 à P20)

## Constats

- Aucun serveur MCP local n'est déclaré dans ce dépôt. L'audit couvre donc les configurations futures.
- La spécification MCP 2026-07-28 retire les sessions du protocole. Un identifiant de session n'authentifie personne.
- Le transport HTTP+SSE est déprécié : signalé, non testé (NOT_TESTED).
- Avec le SDK `mcp` 2.4.1 **sans authentification**, une session HTTP dont l'identifiant est connu est réutilisable par
  un autre client local. Avec authentification, le SDK la refuse à un autre utilisateur (404).

## Politique

1. stdio d'abord : un processus par client et un dépôt imposé par `--repository`.
2. HTTP seulement sur la boucle locale et avec authentification. Un serveur distant exige TLS.
3. Lecture seule par défaut. Une écriture exige un outil autorisé, une confirmation et une clé d'idempotence.
4. Aucun mandataire permanent n'est ajouté.

`python -m devsec.sessions --root CHEMIN` contrôle les configurations. `SessionStore` sert aux futurs serveurs internes :
contexte lié à l'utilisateur, au projet et à l'agent, durée et inactivité bornées, écriture jamais rejouée après une
coupure. Il est en mémoire, propre à un processus, et ne remplace pas l'authentification.

## Laboratoire réel

`devsec/mcp_lab.py` lance `mcp-server-git` et un serveur authentifié, sans réseau externe, sur des dépôts temporaires.
Exécution locale du 28 décembre 2026 : Python 3.12.16, Git 2.53.0, mcp 2.4.1.

| Essai | Résultat |
|---|---|
| GHSA-wmqp-mjqx-wrvr, version 2026.12.18, stdio et HTTP | divulgation reproduite pour l'utilisateur, la requête et le fragment ; pas pour le mot de passe, que Git masque |
| GHSA-wmqp-mjqx-wrvr, version 2026.12.25, mêmes 8 cas | aucune divulgation |
| Masquage DSIG appliqué aux 16 réponses | aucun jeton restant |
| stdio : projets voisins, 40 appels concurrents, coupure | 4 essais sur 4 |
| HTTP sans authentification | 7 protections vérifiées, 1 faiblesse constatée (ci-dessus) |
| HTTP authentifié : vol de session, expiration, écriture répétée | 8 essais sur 8 |

Reproduire dans un environnement jetable installé depuis `mcp-lab.lock.txt` :

```sh
bwrap --unshare-net --unshare-pid --die-with-parent --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp \
  python -B -m devsec.mcp_lab --attendu corrige
```

Le laboratoire refuse de démarrer si une route externe existe. `mcp-lab-vulnerable.txt` ne sert qu'à ce témoin.

## Limites

Les assistants eux-mêmes n'ont pas été connectés à ces serveurs. Les essais portent sur les serveurs et le protocole.
