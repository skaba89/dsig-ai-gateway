# Rapport de sécurité — qualification indépendante (2026-12-08)

Périmètre : dépôt `skaba89/dsig-ai-gateway` (`main` = `cba0024`), branches de
la session 1, installation Ultra-Lite en service sur le VPS OVH. Méthode :
lecture du code et de la CI, constats sur le VPS en lecture seule. **Aucun test
d'intrusion** n'a été réalisé : ce rapport ne remplace pas un audit externe.

## Constats

| # | Constat | Gravité | Recommandation | Propriétaire |
|---|---|---|---|---|
| S1 | **Aucune protection de branche** : l'API GitHub répond 403 (« Upgrade to GitHub Pro or make this repository public ») ; `docs/OWNERSHIP.md` présente `main` comme « protégée », ce qui est **inexact**. Toute personne disposant du droit d'écriture peut pousser sur `main` sans CI | **haute** | GitHub Pro/Team (règles de branche : CI requise, revue, pas de force-push) **ou** discipline documentée + contrôle a posteriori (alerte sur push direct) | DSIG |
| S2 | `docker-compose.yml` orphelin sur le VPS : démarrerait un Ollama vide, publié sur `127.0.0.1:11434`, `MAX_QUEUE 32`, 6 Gio / 4 CPU | haute | renommer (jamais supprimer) : fait par `q04-migrate.sh apply`, réversible par `q04-rollback.sh` | exploitation |
| S3 | Image `ollama/ollama:latest` en service (non figée, 8,63 Go, non scannée) | moyenne | migrer vers `0.40.21` figée (dépôt) et consigner le digest | exploitation |
| S4 | Actions GitHub épinglées par tag, pas par SHA (11) | moyenne | épingler par SHA (Dependabot sait les mettre à jour) | sécurité (session 1) |
| S5 | Réserve mémoire du garde-fou V11-A ≈ 1,14 Gio < 3 Gio exigés ; VPS **sans swap**, **OOM global déjà survenu** le 2026-12-07 | haute (disponibilité des SaaS) | `DSIG_RESERVE_MIN_MIB=3072` ; `OLLAMA_MEM_LIMIT=2g` | V11-A (session 1) |
| S6 | Sauvegardes V0.1 (`backups/*.tar.gz`) **en clair** et contenant `secrets/` | moyenne | `q05-backup.sh` : chiffrement GPG à clé publique, refus si aucun destinataire | exploitation |
| S7 | V0.1 : passerelle en root, clés en clair sur disque (README V0.1) | moyenne | corrigé dans le dépôt (UID dédié, format v2 haché) : effectif après migration | — |
| S8 | Restauration de test : le mot de passe du PostgreSQL jetable passe par `-e` (visible dans `docker inspect`) | faible | conteneur `--network none`, éphémère (`--rm`, tmpfs), mot de passe aléatoire à usage unique : accepté | — |

## Contrôles vérifiés conformes

- Passerelle : non-root (`user` = propriétaire de `keys.json`), `read_only`,
  `cap_drop: ALL`, `no-new-privileges`, port `127.0.0.1:18080` uniquement.
- Ollama : aucun port publié, réseau `private` en `internal: true`, `OLLAMA_NO_CLOUD=1`.
- Seul Caddy publie 80/443 sur toutes les interfaces (constat Q01).
- Secrets : `keys.json` en 0600 ; format V0.1 accepté par l'authentification du
  dépôt ; `05-security.sh` vérifie 401/413, OpenAPI non exposé, non-root.
- Nouvelle route `/metrics` (session 1) protégée par le scope `metrics:read`.
- Contrats : aucune rupture entre `main` et les branches V11/V12 (Q01 §5).
- CI : gitleaks, pip-audit, Trivy HIGH/CRITICAL, licences, bandit.

## Garanties propres aux scripts de qualification

Vérifiées automatiquement par `tests/qualification/test_q_static.py` :

- pas de `docker * prune`, de `docker volume rm`, de `compose down`, de
  `--remove-orphans`, de `git push --force`, de `--no-verify`, ni d'appel à une
  API d'IA payante ;
- tout arrêt passe par `stop_ai_services` (filtre sur le label du projet
  `dsig-ai-gateway` + double vérification) ; le garde-fou n'arrête que
  `ollama`, `worker` et `ml-worker` (la passerelle reste en marche : `/readyz` 503) ;
- la migration est en lecture seule par défaut (`plan`) et exige `CONFIRM=oui` ;
- la sauvegarde refuse de s'exécuter sans chiffrement ; les archives sont en 0600 ;
- le banc refuse `qwen3:8b`, une réserve < 3 Gio, une concurrence > 8 et une rafale > 12 ;
- les sondes de non-régression sont plafonnées (30 requêtes, 2 req/s maximum).
