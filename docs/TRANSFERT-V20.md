# Rapport de transfert : ancien prototype Ultra-Lite V0.1 → DSIG AI Gateway V20

Date : 2026-12-09. Auteur : session Claude « audit indépendant de l'ancien environnement ».

## Périmètre et méthode

- **Aucun accès au VPS par cette session.** Aucune commande n'a été exécutée sur
  le VPS, aucun conteneur, image, volume, service systemd ni fichier du répertoire
  `/home/ubuntu/dsig-ai-gateway-v20` n'a été touché.
- Sources, toutes vérifiables :
  - le prototype tel que livré, dans l'historique git : commit `91f891c` (« V0.1 recette ») ;
  - l'audit Q01 en lecture seule de la session de qualification
    (`docs/qualification/AUDIT-Q01.md`, `evidence/audit-q01-20261208T2017Z.md`) ;
  - les mesures VPS de la campagne V20 (`docs/QUALIFICATION.md` §A) ;
  - les tests manuels de l'exploitant (§B, déclaratifs) ;
  - les exécutions de CI citées par leur numéro.
- Chaque affirmation indique sa source. Ce qui exige une vérification sur le VPS
  est marqué **[à vérifier sur le VPS]**, avec une commande en lecture seule (§10).

## Synthèse

| # | Constat | Gravité | Action |
|---|---|---|---|
| 1 | **V20 et le prototype partagent le nom de projet Compose `dsig-ai-gateway`** (`compose.yaml`, ligne 4, dans les deux). Toute commande `docker compose` lancée depuis l'ancien répertoire agit sur les conteneurs V20 : arrêt, ou recréation avec `ollama:latest`. Mécanisme probable de l'« incident de coordination » déjà consigné | **critique** | geler l'ancien répertoire (§9, étape 1) |
| 2 | La copie V0.1 du VPS **n'est pas** la version livrée : `mem_limit 1792m`, `cpus 1.0`, `restart: "no"` (Q01 §6), contre `6g`, `2.0`, `unless-stopped` dans `91f891c`. Les modifications manuelles ne sont pas tracées | haute | inventaire en lecture seule (§10) avant le retrait |
| 3 | `docker-compose.yml` orphelin dans l'ancien répertoire : il démarrerait un Ollama vide (Q01, S2) | haute | renommer, ne jamais supprimer (§9) |
| 4 | Sauvegardes : V0.1 en clair, **avec les clés** ; l'archive V20 de l'étape 2 est aussi non chiffrée (80 Kio) ; aucune restauration sur le VPS | haute | §1 |
| 5 | Clés V0.1 en clair sur disque, toujours acceptées par V20 | moyenne | migration v2 + rotation (§5) |
| 6 | Marge mémoire étroite : budget GO avec 143 à 245 Mio de marge ; Ollama à 92 % de sa limite ; pas de swap, 6 OOM historiques | haute (disponibilité des SaaS) | §7 |
| 7 | Valeur par défaut `OLLAMA_MEM_LIMIT=3g` du dépôt (NO-GO) ; seul le `.env` du VPS impose `2g` | moyenne | §4 |
| 8 | Deux ruptures de contrat client (enveloppe d'erreur, champs inconnus) | faible aujourd'hui (aucun client connecté) | épinglées par des tests (§6) |

---

## 1. Sauvegardes historiques

| Sauvegarde | Contenu | Chiffrement | Intégrité | Restauration testée | Source |
|---|---|---|---|---|---|
| V0.1 `scripts/10-backup.sh` → `backups/config-<ts>.tar.gz` | `compose.yaml`, `app`, **`secrets` (clés en clair)**, `scripts` ; pas les modèles | **aucun** | aucune empreinte | **jamais** (aucun script de restauration en V0.1) | `91f891c`, SECURITE S6 |
| V20, étape 2 de qualification | configuration Ultra-Lite | **non chiffrée** (`BACKUP_AGE_RECIPIENTS` absent : le script l'annonce et refuse l'export) | manifeste SHA-256 | non | QUALIFICATION §A |
| V20, CI `backup-restore` | données synthétiques, PostgreSQL | age | SHA-256 ; archive altérée refusée | **oui, RTO 1,7 s** (runner) | run 48199039754 |
| Q05 (session indépendante) | configuration, `pg_dump`, inventaire des modèles | GPG à clé publique (obligatoire) | `SHA256SUMS`, manifeste | aller-retour testé en CI ; **pas sur le VPS** | RESTAURATION.md |

Conclusions :

1. **Aucune sauvegarde chiffrée n'existe sur le VPS** pour l'ancien environnement,
   et aucune restauration n'y a été testée.
2. Les archives V0.1 sont des copies en clair des clés d'API encore valides. Leur
   présence, leur nombre et leurs droits ne sont **pas connus de cette session**
   **[à vérifier sur le VPS]**.
3. Les poids des modèles ne sont sauvegardés nulle part. C'est acceptable : ils sont
   retéléchargeables et vérifiables par digest (inventaire Q05).

Recommandation : avant tout retrait, faire une sauvegarde Q05 chiffrée de l'ancien
répertoire, vérifier sa restauration isolée, puis chiffrer ou détruire les archives
V0.1 en clair. Ces trois actions relèvent d'une décision de l'exploitant.

## 2. Benchmarks Qwen3 et BGE-M3 (consolidation)

| Modèle | Environnement | Configuration | Résultat | Latence | Mémoire | Source |
|---|---|---|---|---|---|---|
| qwen3:0.6b | runner (2 vCPU) | Ollama 0.40.21, 2 Gio | **8/16 puis 10/16** (calcul, capitale, sentiment faux) | médiane 0,42 s | — | runs 48189333927, 48191091618 |
| qwen3:0.6b | VPS, V0.1 (exploitant) | 1 vCPU, 1 792 Mio | 5/5 **techniques** (pas d'exactitude) ; réponses parfois tronquées ou imprécises | moyenne 16,1 s, 7,7 tok/s | ≥ 4,67 Gio libres, 0 OOM | QUALIFICATION §B |
| qwen3:0.6b | VPS, V0.1 (exploitant) | 2 vCPU | 5/5 techniques | moyenne 16,2 s, 7,1 tok/s | 0 OOM | QUALIFICATION §B |
| qwen3:1.7b | runner | 2 Gio | **14/16** (deux fois) | médiane 1,12 s | pic 1 830 Mio | run 48191091618 |
| qwen3:1.7b | **VPS, V20, via la passerelle** | 2 Gio | **21/24** (seul échec : capitale 0/3) | médiane **3,1 s**, max 11,7 s | pic **1 879 Mio**, 0 OOM | QUALIFICATION §A |
| qwen3:1.7b + RAG | runner | 2 Gio, BGE-M3 en alternance | **6/6** cités, 4/4 refus hors corpus | médiane 21,5 s | pic 1 831 à 1 869 Mio | `docs/RAG-EVAL.md` |
| BGE-M3 | VPS (exploitant) | V0.1 | similarité factures/factures 0,873 contre factures/agriculture 0,495 | 16,1 s par essai | ≥ 4,31 Gio, 0 OOM | QUALIFICATION §B |
| BGE-M3 | runner | 2 Gio | rappel@3 **0,972**, MRR@5 0,959 (36 questions) ; référence lexicale 0,722 | 0,09 s par recherche | — | `docs/RAG-EVAL.md` |

Lecture critique :

- **qwen3:0.6b doit être écarté** comme modèle de réponse. Sur runner, il obtient 8 à 10 cas sur 16.
  Les « 5/5 » de l'exploitant ne mesurent que la disponibilité, pas l'exactitude.
- **qwen3:1.7b** est le seul candidat. Il est fiable pour le calcul, la traduction, l'extraction et la classification
  (18/18 sur le VPS), mais **jamais pour des questions de connaissance sans RAG**.
- Les deux mesures de BGE-M3 **ne sont pas comparables**. Les 16 s du VPS incluent très probablement
  le chargement à froid du modèle (environ 1,1 Gio) ; les 0,09 s du runner sont des requêtes à chaud.
  Une mesure à chaud sur le VPS reste à faire.
- Les latences de 0.6B entre V0.1 sur le VPS (16 s) et le runner (0,42 s) **ne sont pas comparables** non plus :
  les invites, les longueurs de sortie (38 à 96 tokens contre des réponses courtes), le nombre de vCPU et les limites mémoire diffèrent.

## 3. Audit des anciens scripts (V0.1, commit `91f891c`)

| Script V0.1 | Défaut constaté | Remplacé en V20 par |
|---|---|---|
| `00-preflight.sh` | seuil de 8 Gio supérieur à la RAM disponible du VPS : il bloquait à tort | `00-preflight.sh` + `20-memory-budget.sh` (réserve 3 Gio) |
| `01-bootstrap.sh` | clés générées **en clair** (`{nom: clé}`), sans portée ni expiration | `keys.py` (format v2 haché, portées, rotation avec période de grâce) |
| `04-gateway.sh` | `docker compose up -d --build` **sans `-p` ni `-f`** : découverte implicite du fichier et du projet (cause du risque n° 1) | `41-deploy-release.sh` (porte, sauvegarde, retour arrière automatique) |
| `05-security.sh` | 2 contrôles (401 sans clé ; Ollama non publié) | 8 contrôles (401, clé invalide, 413, OpenAPI caché, non-root, liaison locale, 0600) |
| `10-backup.sh` | archive **en clair avec les secrets**, sans empreinte, sans rotation, sans restauration | `10-backup.sh` (age, SHA-256, rotation, export refusé si non chiffré) + `18-restore-test.sh` |
| `14-qualification.sh` | une seule requête, aucun seuil ; `docker stats` sur **tout** l'hôte | `22-inference-measure.sh`, `24-ovh-qualification.sh` (seuils, verdict) |
| `compose.yaml` | `ollama/ollama:latest` ; passerelle **root** (Dockerfile sans `USER`) | Ollama 0.40.21 figé ; UID non privilégié |
| `app/main.py` | verrou global, 429 immédiat si occupé ; fichier de clés relu à chaque requête ; erreurs `{"detail"}` ; aucune trace ni métrique | limiteur avec file d'attente bornée, `X-Request-ID`, métriques, audit |

## 4. Écarts entre Ultra-Lite V0.1 et V20

| Élément | V0.1 livré (`91f891c`) | V0.1 sur le VPS (Q01) | V20 (dépôt, `.env` VPS) | Impact sur le transfert |
|---|---|---|---|---|
| Projet Compose | `dsig-ai-gateway` | idem | **`dsig-ai-gateway`** | **collision** (risque n° 1) |
| Image Ollama | `latest` | `latest` (8,63 Go) | `0.40.21` figée (`sha256:8079c3b9ed3c`) | l'ancien fichier relancerait `latest` |
| Limite mémoire Ollama | 6g / 2 CPU | **1 792m / 1 CPU** | `2g` (`.env`) ; **3g par défaut** dans `compose.yaml` | si le `.env` est perdu : NO-GO budgétaire |
| Modèle par défaut | qwen3:1.7b | 0.6b testé | qwen3:1.7b | — |
| Clés | en clair, format V0.1 | `keys.json` 0600 | v2 haché ; V0.1 toujours accepté | à migrer (§5) |
| Passerelle | root | root (S7) | non-root, lecture seule, `cap_drop ALL` | gain |
| Routes | `/healthz`, `/v1/chat` | idem | + `/readyz`, `/metrics`, `/v1/models`, `/v1/usage`, `/v1/jobs`, `/v1/rag/*`, `/v1/documents/*`, `/v1/admin/*` | rétrocompatible (§6) |
| Quotas | aucun | aucun | Valkey seulement (profil Enterprise) ; Ultra-Lite : limiteur seul | identique en Ultra-Lite |
| Garde-fou mémoire | aucun | aucun | `21-ai-watchdog.sh` (réserve 3 Gio) | n'en activer **qu'un** (Q01 §8) |
| Observabilité | aucune | aucune | Prometheus/Alertmanager (non déployés) | — |
| Redémarrage | `unless-stopped` | **`no`** | `unless-stopped` | V20 redémarre seul après un reboot ; à confirmer voulu |
| Volume des modèles | `dsig-ai-gateway_models` | idem (8,8 Gio : 0.6b, bge-m3, 4b, 8b) | **même volume** (choix de Q04) | **partagé** : ne jamais le supprimer au retrait |

## 5. Risques de sécurité

| # | Risque | Gravité | Recommandation (exécutant) |
|---|---|---|---|
| R1 | Collision de projet Compose : une commande dans l'ancien répertoire arrête ou remplace V20 | critique | gel et renommage des fichiers Compose de l'ancien répertoire (exploitant, §9) |
| R2 | Clés V0.1 en clair dans l'ancien `secrets/keys.json`, dans les archives V0.1 et dans la copie de migration, toujours valides | haute | sur V20 : `python scripts/keys.py migrate` (copie V0.1 à chiffrer ou détruire), puis `rotate` des clés distribuées, avec période de grâce (exploitant V20) |
| R3 | Sauvegardes en clair (V0.1 et étape 2 de V20) | haute | `BACKUP_AGE_RECIPIENTS` (V20) ou Q05 GPG ; chiffrement puis destruction des archives en clair (exploitant) |
| R4 | `ollama/ollama:latest` toujours présent ; l'ancien `compose.yaml` le relancerait | moyenne | à supprimer par identifiant d'image après la période d'observation, jamais par `prune` (exploitant) |
| R5 | `docker-compose.yml` orphelin (S2) | haute | renommer (Q04 le fait, réversible) |
| R6 | Aucune protection de branche sur GitHub (S1, offre gratuite en dépôt privé) | haute | GitHub Team, ou contrôle a posteriori (DSIG) |
| R7 | Actions GitHub épinglées par tag : 31 occurrences, 0 par SHA (S4, **toujours ouvert**) | moyenne | épinglage par SHA + Dependabot (développement) |
| R8 | Clé de qualification (scope `chat`) créée pour la campagne VPS | faible | la révoquer (`keys.py disable`) à la fin des campagnes (exploitant V20) |
| R9 | qwen3:4b et qwen3:8b dans le volume (7,2 Gio) : non qualifiés, non chargeables sous 2 Gio ; la passerelle les refuse (`AI_ALLOWED_MODELS`) | faible | `ollama rm` sur décision, pour libérer le disque |

Aucun test d'intrusion n'a été réalisé : ce tableau ne remplace pas un audit externe.

## 6. Tests de non-régression préparés

**A. Contrat client V0.1 → V20** : `tests/unit/test_v01_compat.py`, 7 tests exécutés en CI. Ils rejouent les
appels d'un client V0.1 avec des clés au format V0.1 et vérifient :

- les trois clés V0.1 fonctionnent sans changement ; mêmes champs `model` et `text` ;
- les limites sont conservées : invite de 6 000 caractères, 256 tokens, corps de 32 Kio (413) ;
- 401 sans clé ou avec une clé invalide ; `/healthz` répond 200 ;
- **les ruptures sont épinglées** :
  - les erreurs passent de `{"detail": …}` à `{"error": {code, message, request_id}}` ;
  - un champ inconnu (par exemple `temperature`) renvoie 422.

  Impact actuel : **aucun**. Aucune application DSIG n'appelle la passerelle (drapeaux V16 désactivés).
  À communiquer avant le premier pilote.

**B. Non-régression des SaaS (Q06)** : référence mesurée le 2026-12-08 avec l'IA arrêtée. Elle couvre 7 applications et 30 conteneurs
(`evidence/nonreg-baseline-20261208T200415Z.json`). **Il manque encore la comparaison pendant que V20 tourne** :
`nonregression.py compare`. Sa mise en œuvre appartient à la session V20 ou à l'exploitant.

**C. Contrôles de bascule** à rejouer par la session V20 après chaque intervention (lecture seule, §10) :

- les conteneurs du projet proviennent du répertoire V20 (étiquette `config_files`) ;
- `05-security.sh` réussit 8/8 ;
- `/readyz` répond `ready` ;
- aucun nouvel OOM.

## 7. Analyse indépendante des performances

- **Mémoire, le facteur limitant.** Ollama atteint 1 879 Mio sur 2 048 (92 %). L'hôte garde au minimum
  3 996 Mio disponibles pour une réserve de 3 072. Le budget, lui, ne passe GO qu'avec 143 à 245 Mio de marge.
  Une hausse de l'empreinte des SaaS de 250 Mio suffit donc à rendre le budget NO-GO.
  - Le contexte figé à 2 048 tokens et un seul modèle chargé sont les protections qui tiennent ce résultat :
    **ne pas les relâcher**.
  - Le chargement en alternance de BGE-M3 et qwen3:1.7b tient sous 2 Gio : pic de 1 869 Mio sur runner.
    Ce n'est **pas encore mesuré sur le VPS**.
- **Latence.**
  - Réponses courtes : médiane de 3,1 s sur le VPS contre 1,12 s sur runner. Les jeux de cas sont proches
    mais pas identiques, ce qui fait un facteur d'environ 2,8, cohérent avec 1 vCPU effectif par inférence.
  - Réponses RAG : environ 21 s sur runner. Il faut prévoir **au moins autant sur le VPS**,
    soit un usage asynchrone ou des écrans qui tolèrent l'attente.
  - Une seule inférence à la fois : le débit soutenu reste de l'ordre de quelques requêtes par minute.
- **CPU.** L'exploitant ne mesure aucun gain entre 1 et 2 vCPU pour 0.6B (16,1 s contre 16,2 s). Rien ne justifie
  d'allouer plus de CPU à Ollama aux dépens des SaaS sans nouvelle mesure.
- **Non mesuré** : charge, contention avec les SaaS en pleine activité, BGE-M3 à chaud sur le VPS,
  OCR, profil Enterprise (NO-GO budgétaire sur ce VPS : 9 024 Mio requis).

## 8. Consolidation des preuves et recommandations

| Domaine | Preuve la plus forte disponible | Niveau |
|---|---|---|
| Socle Ultra-Lite V20 | VPS : installation, readiness, sécurité 8/8, 0 OOM | qualifié techniquement sur la cible |
| Inférence qwen3:1.7b | VPS 21/24 via la passerelle | partiel (connaissance sans RAG exclue) |
| RAG | runner : BGE-M3 et 1.7B réels sous 2 Gio | CI uniquement ; Enterprise NO-GO sur ce VPS |
| Sauvegarde et restauration | CI (RTO 1,7 s) | **rien sur le VPS** |
| Non-régression des SaaS | référence avec l'IA arrêtée | **pas de mesure pendant l'IA** |
| Ancien prototype | Q01 en lecture seule + `91f891c` | divergences non tracées (constat 2) |

Recommandations, par ordre de priorité :

1. **Geler l'ancien répertoire** (§9, étape 1) **avant toute autre intervention**, puisque le projet Compose est partagé.
2. Mettre en place une sauvegarde chiffrée (age ou GPG) et un test de restauration **sur le VPS**.
3. Migrer les clés vers le format v2 et faire tourner les clés distribuées ; révoquer la clé de qualification.
4. Mesurer la non-régression des SaaS **pendant** que V20 tourne (Q06 `compare`).
5. Mettre `OLLAMA_MEM_LIMIT=2g` par défaut dans le dépôt (aujourd'hui `3g`). C'est du ressort de la session V20.
6. Épingler les actions GitHub par SHA ; protéger les branches.

## 9. Plan de retrait de l'ancien prototype (sans suppression)

Chaque étape est exécutée **par l'exploitant**, sur autorisation, en coordination avec la session V20.
Une seule personne intervient sur le VPS à la fois. **Rien n'est supprimé** dans ce plan.

| Étape | Action | Réversible | Préalable |
|---|---|---|---|
| 0 | Inventaire en lecture seule (§10) ; empreintes SHA-256 de l'ancien répertoire | — | aucun |
| 1 | **Gel** : renommer `compose.yaml` et `docker-compose.yml` de l'ancien répertoire en `*.retired-<ts>` ; y déposer un fichier `RETIRED.txt` qui pointe vers V20 ; interdire toute commande `docker compose` depuis ce répertoire | oui (renommage) | vérifier qu'aucun conteneur ne porte `config_files` = ancien répertoire |
| 2 | Sauvegarde Q05 chiffrée de l'ancien répertoire, puis restauration isolée vérifiée | — | clé publique DSIG |
| 3 | Secrets : migration v2 sur V20, rotation des clés distribuées, chiffrement des archives V0.1 en clair | rotation : période de grâce | étape 2 |
| 4 | Passage de l'ancien répertoire en lecture seule (`chmod -R a-w`) pendant 30 jours d'observation | oui | étapes 1 à 3 |
| 5 | Images `ollama:latest` et `dsig-ai-gateway-gateway` conservées, étiquetées `pre-migration-<ts>` | oui | — |
| 6 | Au bout de 30 jours sans incident, avec la non-régression Q06 pendant l'IA réussie et une restauration testée : **décision DSIG** de supprimer les images (par identifiant, jamais `prune`) et l'archive de l'ancien répertoire | non | décision écrite |

À ne jamais faire au retrait :

- toucher au volume `dsig-ai-gateway_models`, **partagé avec V20** ;
- lancer `docker compose down` ou `docker compose rm` depuis l'ancien répertoire ;
- lancer un nettoyage Docker global (`prune`).

Retour arrière : `scripts/qualification/q04-rollback.sh` (session indépendante).

## 10. Vérifications en lecture seule à faire sur le VPS

Ces commandes ne modifient rien. Elles sont à lancer par l'exploitant ou par la session V20, à leur convenance.

```bash
# Origine des conteneurs du projet (doit pointer vers ~/dsig-ai-gateway-v20)
docker ps -a --filter label=com.docker.compose.project=dsig-ai-gateway \
  --format '{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Label "com.docker.compose.project.config_files"}}'
# Ancien répertoire : fichiers Compose présents et dernière modification
ls -la /home/ubuntu/dsig-ai-gateway/*.y*ml
# Sauvegardes V0.1 : noms, tailles, droits (sans extraire ni afficher le contenu)
ls -la /home/ubuntu/dsig-ai-gateway/backups/ 2>/dev/null
# Écart de configuration entre l'ancien et le nouveau répertoire (sans secrets)
diff <(grep -v -i key /home/ubuntu/dsig-ai-gateway/compose.yaml) \
     <(grep -v -i key /home/ubuntu/dsig-ai-gateway-v20/compose.yaml)
# Mémoire et OOM depuis le démarrage
grep MemAvailable /proc/meminfo; grep oom_kill /proc/vmstat
```

## Transfert : ce que reprend la session V20

1. Les risques 1 (collision de projet Compose) et 7 (valeur par défaut `3g`).
2. Les tests `tests/unit/test_v01_compat.py`, à garder verts.
3. Les recommandations 2 à 5 du §8.

**Hors du périmètre de cette session :** toute exécution sur le VPS et toute modification du répertoire V20.
