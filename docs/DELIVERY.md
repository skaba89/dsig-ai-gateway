# Livraison (V19) : GHCR, SBOM, signature, porte REC/PRD, retour arrière

Rien dans ce lot ne déploie automatiquement. La chaîne s'arrête à des images
publiées (privées) sur ghcr.io ; le déploiement est une action de l'exploitant
sur le VPS, après une porte de contrôle.

## 1. Construction et publication (`.github/workflows/release.yml`)

| Déclencheur | Effet |
|---|---|
| pull request (app, ml, workflow) | construction des deux images, Trivy, SBOM, **chaîne de signature vérifiée** avec un registre et une clé jetables ; rien n'est publié |
| tag `v*` ou déclenchement manuel | idem + publication `ghcr.io/<owner>/dsig-ai-{gateway,ml}:<version>`, signature cosign et attestation SBOM, manifeste `release-<version>.json` (artefact) |

Signature : le dépôt est privé ; la signature *keyless* publierait l'identité du
dépôt dans le journal public Rekor. La chaîne signe donc avec une **clé de
l'organisation**, sans envoi au journal. **À faire par DSIG** (non fait) :

```bash
cosign generate-key-pair                          # sur un poste de confiance
gh secret set COSIGN_PRIVATE_KEY < cosign.key     # + COSIGN_PASSWORD
cp cosign.pub deploy/cosign.pub && git add deploy/cosign.pub   # clé publique versionnée
```

Sans ce secret, les images publiées sont marquées `signed: false` et la porte
les **refuse en PRD**.

## 2. Porte de mise en production (`scripts/release_gate.py`)

| Contrôle | REC | PRD |
|---|---|---|
| Références `ghcr.io/...@sha256:` (jamais une étiquette mobile) | exigé | exigé |
| Trivy HIGH/CRITICAL corrigeables : aucun | exigé | exigé |
| SBOM présent | exigé | exigé |
| Signature vérifiée avec `deploy/cosign.pub` | avertissement | **exigé avec l’annotation `git_sha` du manifeste** |
| Dernière qualification OVH complète sur la cible | avertissement | **exigé pour le même hôte, profil, commit et la même empreinte Gateway** |
| Budget mémoire courant (`scripts/20-memory-budget.sh`) = GO | exigé | exigé |

## 3. Déploiement et retour arrière (`scripts/41-deploy-release.sh`)

```bash
gh run download <run> -n release-0.5.0            # manifeste
CONFIRM_DEPLOY=yes bash scripts/41-deploy-release.sh release-0.5.0.json rec
```

Porte → sauvegarde → mémorisation de l'image en service → `docker pull` par
empreinte → redémarrage de la **passerelle seule** → `/readyz` + contrôles de
sécurité ; en cas d'échec, retour automatique à l'image précédente. Ollama, les
volumes, Caddy et les autres applications ne sont pas touchés. REC et PRD
diffèrent par la sévérité de la porte ; un environnement REC séparé sur le VPS
n'existe pas aujourd'hui (décision DSIG, et budget mémoire à refaire).

Sur un hôte de recette OVH isolé destiné à accueillir ce profil, l’exploitant
checkout le SHA du manifeste et installe d’abord l’image publiée en REC après
autorisation. La qualification s’exécute ensuite sur l’image qui tourne déjà.
Fournir préalablement `QUALIFICATION_KEY` dans l’environnement de la session.

```bash
CONFIRM_OVH=yes QUALIFICATION_EXISTING_RELEASE=yes bash scripts/24-ovh-qualification.sh
```

Ce mode vérifie la disponibilité de la Gateway et relève son conteneur et son
empreinte avant et après les contrôles. Il conserve le profil, le commit et
l’empreinte de l’hôte dans le rapport. La porte PRD écarte les rapports
d’audit, les répétitions CI et les installations construites localement.
La recette de ce script couvre le profil Ultra-Lite. Pour Business Quality,
la cible devra aussi disposer de PostgreSQL, de la migration 0008 et d’une
validation métier des deux applications.

## 4. Caddy (`deploy/caddy/dsig-ai-gateway.caddy`)

Extrait de référence, **jamais appliqué automatiquement**. Recommandation :
ne pas exposer la passerelle (appels backend → `127.0.0.1:18080`). Si une
exposition est décidée : liste d'IP autorisées, `/metrics` et `/docs` jamais
publics, corps limité à 12 Mo, HSTS. Le Caddy est partagé : `caddy validate`
puis accord DSIG avant toute modification.

## Ce qui est prouvé, ce qui ne l'est pas

- Prouvé en CI (PR) : construction des deux images, Trivy, SBOM (> 50 composants),
  signature puis vérification cosign et refus d'une clé étrangère (registre jetable),
  logique de la porte (tests unitaires).
- Non prouvé : publication réelle sur ghcr.io (aucun tag poussé), signature avec la
  clé DSIG (inexistante), déploiement sur le VPS, application de l'extrait Caddy.
