# Guide de déploiement et de qualification OVH (V11-A)

Ce guide est exécuté **par l'exploitant DSIG** sur le VPS. Les auteurs du
dépôt n'ont pas accès au VPS ; aucune commande ci-dessous n'a encore été
exécutée sur OVH. Les résultats ne valent qu'une fois les fichiers
`state/*.json` produits sur le VPS lui-même.

## Budget mémoire : formule et valeurs

Le seuil n'est plus une constante (l'ancien préflight exigeait 3 Gio, alors
que les seules limites des conteneurs IA totalisent 3,5 Gio : il pouvait
autoriser une installation qui menace les autres SaaS).

```
requis = Σ mem_limit des services IA   (pire cas : un conteneur peut atteindre sa limite)
       + 64 Mio × nombre de conteneurs (shim containerd, réseau, tampons)
       + max(3 Gio, 10 % de la RAM)    (réserve pour les SaaS DSIG et le cache disque)
GO ⇔ MemAvailable (+ mémoire déjà prise par les services IA de ce projet) ≥ requis
```

Réserve de **3 Gio** minimum : le VPS n'a pas de swap et a subi un OOM global
le 2026-12-07 (audit indépendant, `docs/qualification/AUDIT-Q01.md` §7).
L'ancien plancher (1 Gio, soit 1 167 Mio avec 10 %) est abandonné.

| Profil | Services | Limites | Surcoût | Réserve | **Requis** | VPS (5,6 à 5,9 Gio dispo. au repos) |
|---|---|---|---|---|---|---|
| Ultra-Lite, défaut | ollama 4 Gio, gateway 512 Mio | 4 608 Mio | 128 Mio | 3 072 Mio | **7 808 Mio** | **NO-GO** sur le VPS actuel (5,6 à 5,9 Gio) |
| Ultra-Lite, `OLLAMA_MEM_LIMIT=2g` | ollama 2 Gio, gateway 512 Mio | 2 560 Mio | 128 Mio | 3 072 Mio | **5 760 Mio** | historique 1.7B seulement ; **incompatible avec qwen3:4b-q4_K_M** |
| Enterprise | + postgres 768 Mio, valkey 256 Mio, worker 1 Gio | 6 656 Mio | 320 Mio | 3 072 Mio | **10 048 Mio** | NO-GO calculé |

Le modèle principal est `qwen3:4b-q4_K_M` (Apache-2.0, quantification Q4, environ
3,4 Gio résidents). Il exige `OLLAMA_MEM_LIMIT=4g` et au moins **7 808 Mio**
disponibles avant installation. Le VPS OVH actuel (5,9 Gio disponibles au
repos) reste **NO-GO** pour ce modèle : aucun déploiement n'est autorisé
tant que l'hôte ne couvre pas ce budget. `scripts/20-memory-budget.sh` tranche
sur la machine, pas ce tableau.

Les mesures 2026-12-09 de `qwen3:1.7b` sous 2 Gio (14/16, capitale en échec)
restent l'historique. Ce modèle n'est plus le défaut ni dans la liste blanche.

Le profil standard n'autorise que `qwen3:4b-q4_K_M`. `qwen3:0.6b` est exclu des
appels chat/RAG par défaut et n'est jamais sélectionné automatiquement.
Après qualification, l'exploitant peut l'ajouter explicitement à
`AI_ALLOWED_MODELS` et le demander par son nom ; une demande explicite non
autorisée reste refusée. Le script de modèles ne le
télécharge qu'avec l'opt-in `QUALIFY_0_6B_FALLBACK=1` et si la mémoire libre
atteint au moins la réserve hôte (3 Gio minimum) plus les 1 200 Mio estimés.
Ce seuil ne constitue pas une qualification métier ou une validation sur le
VPS ; le préflight et les mesures locales de l'exploitant restent requis.

Les seuils peuvent être **relevés** par variables (`DSIG_RESERVE_MIN_MIB`,
`DSIG_RESERVE_PCT`, `DSIG_OVERHEAD_PER_CONTAINER_MIB`) ; une valeur sous le
plancher est refusée par `scripts/membudget.py`. Le « GO calculé » ci-dessus
est une arithmétique sur les chiffres annoncés, pas une mesure.

## Séquence

```bash
cd /opt/dsig-ai-gateway && git pull           # ou git clone
cp config/saas-endpoints.example config/saas-endpoints.txt
$EDITOR config/saas-endpoints.txt             # URL de santé réelles des SaaS

# 1) Lecture seule : audit, instantané SaaS, budget mémoire. Ne démarre rien.
bash scripts/24-ovh-qualification.sh

# 2) Après autorisation DSIG explicite :
QUALIFICATION_KEY=<clé de scope chat> CONFIRM_OVH=yes bash scripts/24-ovh-qualification.sh
```

L'étape 2 enchaîne, avec arrêt au premier échec bloquant : sauvegarde
(`10-backup.sh`), installation Ultra-Lite (`02`, `03`, `04`), garde-fou en
simulation, inférence réelle mesurée (`22-inference-measure.sh`), contrôles de
sécurité HTTP (`05-security.sh`), instantané SaaS « après » et comparaison.

Pour qualifier une image signée et publiée par empreinte, utiliser
`QUALIFICATION_EXISTING_RELEASE=yes` après son installation sur la cible de
recette isolée et avec le checkout du commit du manifeste. Ce mode utilise le
conteneur en service et relève l’empreinte observée avant et après les tests.
La lecture seule et la répétition GitHub restent des preuves distinctes.
[Procédure de livraison](DELIVERY.md)

## Preuves produites (à archiver)

| Fichier | Contenu |
|---|---|
| `state/audit-<ts>.txt` | audit lecture seule de l'hôte |
| `state/budget-<ts>.json` | budget mémoire calculé |
| `state/inference-<ts>.json` | pic mémoire par conteneur, MemAvailable minimal, latences, OOM (Docker + noyau), verdict fonctionnel |
| `state/saas-before-<ts>.json`, `state/saas-after-<ts>.json`, `state/saas-diff-<ts>.json` | non-régression des SaaS |
| `state/ovh-qualification-<ts>.json` | verdict GO / NO-GO par étape |

## Garde-fou mémoire

`scripts/21-ai-watchdog.sh` arrête **uniquement** `ollama`, `worker`,
`ml-worker` de ce projet si, sur 2 échantillons consécutifs,
`MemAvailable < réserve` ou PSI `full avg10 > 10`. La passerelle reste
démarrée (`/readyz` = 503) ; les SaaS appliquent leur mode dégradé.
Chaque déclenchement est consigné dans `state/watchdog.log`.

Installation (manuelle, après lecture des unités) :

```bash
sudo cp deploy/systemd/dsig-ai-watchdog.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now dsig-ai-watchdog.timer
DRY_RUN=1 bash scripts/21-ai-watchdog.sh --once   # vérifier d'abord en simulation
```

## Ce qui n'est jamais fait

Pas de `docker system prune`, pas de suppression de volume, pas d'arrêt d'un
autre projet, pas de modification de Caddy, DNS ou pare-feu, pas de profil
Enterprise sur ce VPS, pas de test de charge sur les SaaS de production.

## Répétition en CI

Le workflow `ovh-rehearsal` exécute les deux étapes sur un runner GitHub
(mesuré : 2 vCPU, 7 932 Mio) avec Ollama 0.40.21, `qwen3:0.6b` et `qwen3:1.7b`
réels, `OLLAMA_MEM_LIMIT=2g` et un faux SaaS tiers. Il prouve que les scripts
fonctionnent de bout en bout ; **il ne qualifie pas le VPS OVH** (matériel,
mémoire disponible et voisins différents).

Résultats réels de la répétition du 2026-12-08 (run 48189333927, runner) :

| Modèle | Cas réussis (8 cas × 2) | Échecs | Latence médiane | Verdict |
|---|---|---|---|---|
| qwen3:0.6b | 8/16 | calcul, capitale, sentiment, oui/non | 0,42 s | PARTIAL |
| qwen3:1.7b | 14/16 | capitale de la Guinée (connaissance) | 1,18 s | PARTIAL |

Pic mémoire d'Ollama 1 847 Mio, MemAvailable minimal 5 104 Mio, aucun OOM.
Conclusion provisoire : **qwen3:0.6b n'est pas utilisable pour des réponses
factuelles en français** ; qwen3:1.7b est le candidat, sous réserve de mesure
sur le VPS. Aucun des deux ne doit répondre seul à une question de
connaissance sans RAG.

## Un seul garde-fou permanent

La qualification indépendante (`scripts/qualification/`) fournit aussi
`vps_guard.py`. N'en activer **qu'un** en permanence : le timer
`dsig-ai-watchdog` ci-dessus (même réserve de 3 Gio) ; `vps_guard.py watch`
reste l'outil des sessions de mesure.
