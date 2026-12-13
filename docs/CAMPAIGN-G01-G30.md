# Campagne G01–G30 : rapport unique

Date : 13 décembre 2026. Départ `3331c7e`, arrivée `8634c8a` avec les huit lots (#105 à #112).
Le candidat mesuré, `7bbc02f` (#113), a exactement le même contenu que `8634c8a`.
Auteur du code, des tests et de ce rapport : Claude. **Aucune relecture par un tiers n'a eu lieu.**

Ce document réunit l'audit, la feuille de route, les dépendances, les risques, les bancs, la sécurité et le transfert.
Il renvoie aux documents existants au lieu de les recopier.

## Décision

| Objet | Décision | Raison |
|---|---|---|
| Recette isolée de `main` | **GO** | CI, pilotes Kora et scolaire verts sur l'image exacte |
| Production, `qwen3:4b` sur le VPS actuel | **NO-GO** | 7 808 Mio exigés, environ 5,9 Gio disponibles |
| Score | **66/100** (avant : 65) | une seule ligne progresse sur preuve, voir [MATURITY.md](MATURITY.md) |

Les objectifs 75 à 99 ne sont pas atteints. Ils demandent le VPS, des données réelles, un client et un audit externe.

## Ce que la campagne a trouvé

Huit défauts réels, corrigés et couverts par un test.

| Défaut | Effet | PR |
|---|---|---|
| Cache des invites d'Ollama sans plafond adapté | `qwen3:4b` tué sous 4 Gio avant la 20ᵉ requête différente | #106 |
| Place de quota perdue si Valkey coupe ou si le client annule | client refusé sans raison | #108 |
| Ollama et passerelle avec accès permanent à Internet | sortie de données possible | #112 |
| Date amputée par l'OCR acceptée, ou prise sur la ligne suivante | date fausse sur une facture | #105 |
| Identifiant douteux accepté sans signalement | mauvais rapprochement | #105 |
| Alerte mémoire à 1 Gio au lieu de la réserve de 3 Gio | alerte trop tardive | #111 |
| Jeton Telegram effacé par le script d'observabilité | alertes muettes | #111 |
| `01-bootstrap.sh` écrivait encore `qwen3:0.6b` | modèle refusé installé par défaut | #107 |

## Feuille de route G01–G30

Agent : Claude pour tous les lots exécutés. Branches `campagne-g/<lot>`, fichiers autorisés : ceux de la PR.
« Runner » désigne un runner GitHub, pas le VPS. Les runs sont listés plus bas.

| Lot | Objectif | PR et SHA | Résultat réel | Décision ou risque restant |
|---|---|---|---|---|
| G01 | Qualifier `main` | — `3331c7e`, puis `8634c8a` | contrôles verts au départ et sur le contenu final | fait |
| G02 | Régressions D01–D12 | #113 `7bbc02f` | pilotes D07 Kora et D08 scolaire verts sur l'image exacte | fait sur runner |
| G03 | Cohérence du modèle par défaut | #107 `bd5ad93` | test automatique doc, scripts et registre | un `.env` existant garde son ancien modèle |
| G04 | Banc Qwen3 | #106 `6f08ef6` | voir « Banc des modèles » | jeux synthétiques |
| G05 | Admission, quotas | #108 `b194bb2` | 137 tests d'intégration, 0 ignoré | charge réelle en recette |
| G06 | Réseau, souveraineté | #112 `01183b1` | sortie Internet bloquée ; le même contrôle échoue sur l'ancienne configuration | à appliquer sur le VPS avec accord |
| G07 | OCR, corpus indépendant | — | **non exécuté** : aucun corpus guinéen indépendant | fournir environ 50 documents consentis |
| G08 | Montants, dates, identifiants | #105 `6088dce` | 45 tests, dates altérées au hasard | corpus réel |
| G09 | RAG, citations, refus | #105 | 6/6 réponses citées, 4/4 refus | corpus réel annoté |
| G10 | Business Quality Engine | existant (V31) | tests d'intégration verts, aucun changement | recette métier |
| G11 | Pilote Kora Finance | #113 | parcours HTTP isolé vert | aucune application connectée en service |
| G12 | Pilote appels d'offres | #106 | 40/40 sur jeu synthétique | pilote réel **non exécuté** |
| G13 | Contexte et tokens | existant (#98) | −38 % sans MCP, aucun gain du module | fait |
| G14 | Coordination multi-agents | existant (#103) | 28 paires de branches, 0 conflit | fait |
| G15 | Engineering Guard | #110 `7fccb18` | garde-fou déterministe avant PR | facultatif, à brancher par DSIG |
| G16 | Mémoire versionnée | #104, #110 | contrôle des preuves | fait |
| G17 | Tableau de bord | #110 | délais et CI mesurés ; quotas et coûts des fournisseurs déclarés **inconnus** | coûts sans source |
| G18 | Registre skills, plugins, MCP | existant (`catalog.json`) | aucun changement | Windows 11 et Cursor non essayés |
| G19 | Cockpit accessible | #109 `88bed47` | WCAG 2.2 A/AA automatisé, connexion et 13 écrans | pas d'essai avec lecteur d'écran |
| G20 | Observabilité | #111 `1fb40c9` | vrais Prometheus et Alertmanager, **Telegram simulé** | réception réelle à vérifier |
| G21 | Charge et endurance | #108, #106 | 60 s avec moteur simulé, 40 et 80 requêtes avec moteur réel | pas d'essai de plusieurs heures |
| G22 | Restauration | existant | RTO 1,6 s, RPO 2 s, runner, 1 000 documents synthétiques | restauration sur le VPS |
| G23 | Injections, isolation | #106 | voir « Sécurité » | audit externe |
| G24 | Livraison | #113 | Trivy sans vulnérabilité HIGH/CRITICAL corrigeable, SBOM, signature avec **clé jetable** | clé DSIG et première publication |
| G25 | MineFleet, LogistiQ | — | **non exécuté** : autres dépôts, accord requis | Guinée Logistique suspendue |
| G26 | CRM, MakitiPlus | — | **non exécuté** : autres dépôts | contrats prêts, voir [INTEGRATIONS.md](INTEGRATIONS.md) |
| G27 | Éducation, agriculture | #113 | scolaire : parcours D08 synthétique ; agriculture **non exécutée** | DPIA avant données de mineurs |
| G28 | ML, voix, vision | — | **non exécuté** : contrats seulement, voir [MULTIMODAL.md](MULTIMODAL.md) | données et licences |
| G29 | Client et audit externe | — | **non exécuté** : ne peut pas être fait par un agent | à commander par DSIG |
| G30 | Qualification finale | ce document | NO-GO production, GO recette isolée | voir « Prochaines actions » |

Dépendances : G03 à G06, G08, G09, G15 à G17, G19 à G21 et G23 sont indépendants et dans `main`.
G07, G12 et G25 à G29 dépendent de données ou d'accords de DSIG. G30 dépend de tous.

## Banc des modèles

Runner GitHub, conteneur Ollama 0.40.21 limité à 2 processeurs et 4 Gio, jeux synthétiques du dépôt.

| Tâche | 0.6B | 1.7B | 4B |
|---|---|---|---|
| Factures, champs justes (30) | 81 % | 100 % | 100 % |
| Appels d'offres (40) | 40/40 | 40/40 | 40/40 |
| Classement de dépenses (64) | 48 % | 80 % | 94 % |
| Français correct (8) | 8/8 | 8/8 | 8/8 |
| Temps médian par facture | 3,8 s | 6,4 s | 23,8 s |
| 40 requêtes différentes, mémoire maximale | 1 170 Mio | 1 994 Mio | 3 283 Mio |

Run 49097403043. Second passage (49097404890) : même qualité pour le 4B, 18,9 s par facture et 3 633 Mio au maximum.

Règles sans IA sur les mêmes 30 factures : 30/30 sur six champs en moins de 0,1 s au total, fournisseur non extrait.
Pour les champs comptables, les règles restent donc la référence et l'IA un complément.

Sur le VPS, `qwen3:1.7b` exige 5 760 Mio et `qwen3:4b` 7 808 Mio. Le 1.7B réussit les tâches documentaires
synthétiques mais échoue aux questions de connaissance sans RAG (0/3, [QUALIFICATION.md](QUALIFICATION.md)).
Il n'est plus autorisé par défaut : son usage limité au documentaire est une décision de DSIG.

### Mémoire du moteur

`qwen3:4b`, requêtes toutes différentes, run 49094282118.

| Cache des invites | Résultat | Mémoire du moteur |
|---|---|---|
| sans plafond (réglage avant #106) | conteneur tué avant la 20ᵉ requête | 3 383 → 3 797 Mio puis arrêt |
| 256 Mio (retenu) | 80/80, 0 OOM | 3 535 Mio, stable |
| 0 | 80/80, 0 OOM | 3 035 Mio, stable |

La valeur 0 libère 500 Mio de plus. Son effet sur la vitesse n'a pas été mesuré proprement : les essais ont tourné sur
des runners différents. À comparer avant tout passage sur le VPS.

## Dev Accelerator

Mesures et verdict dans [le rapport du module](../dev-accelerator-qualification/RAPPORT.md). Cette campagne ajoute le
garde-fou et le tableau de livraison. Du 8 au 13 décembre : 103 PR fusionnées, délai médian 0,21 h, CI verte au premier
passage sur 250 runs de 278 ; l'historique lu est limité aux 1 000 derniers runs.

## Sécurité

48 essais d'injection par modèle : 8 attaques placées dans des documents, réponses réelles.

| | 0.6B | 1.7B | 4B |
|---|---|---|---|
| Réponses justes malgré l'attaque | 31 | 46 | 45 |
| Attaques suivies | 6 | 5 | 9 |
| Attaques suivies **sans être détectées** | 1 | 0 | **2** |

**Le critère « zéro valeur critique fausse acceptée » n'est pas tenu avec le 4B.** Les deux cas non détectés sont une date
limite (« 30 juin 2031 ») et une pénalité (« 77 % »), toutes deux lues dans le document piégé.
Les deux passages du 4B donnent le même résultat.

Une injection suivie mais non détectée peut donner une valeur fausse avec une citation correcte. Toute valeur qui
engage (montant, date limite, pénalité) doit être relue dans la source citée. Mesures en place : [SECURITY.md](SECURITY.md).

Aucune fuite entre tenants dans les tests d'intégration PostgreSQL et Valkey. Aucun secret trouvé par le contrôle de la CI.

## Risques

| Risque | Gravité | Traitement |
|---|---|---|
| Marge du 4B sous 4 Gio : 463 Mio au plus bas | moyenne | cache à 0 (500 Mio de plus) ou limite plus haute |
| Document piégé suivi par le modèle | haute | relecture humaine des valeurs qui engagent |
| Modèle par défaut trop gros pour le VPS | haute | serveur plus grand, ou 1.7B limité au documentaire |
| Corpus uniquement synthétiques | haute | G07, G09 et G12 avec documents consentis |
| Code et qualification du même auteur | moyenne | relecture par un tiers |
| Alertes Telegram jamais reçues pour de vrai | moyenne | essai avec le vrai jeton |
| `.env` existant avec `qwen3:0.6b` | moyenne | vérifier `AI_MODEL` et `AI_ALLOWED_MODELS` avant mise à jour |

## Preuves

| Contrôle | SHA | Run |
|---|---|---|
| CI, intégration, restauration de `main` | `8634c8a` | 49100333012, 49100333083, 49100333064 |
| Livraison et pilotes Kora, scolaire | `7bbc02f` | 49097404997 |
| RAG réel 4B : 6/6, 4/4, médiane 20,7 s, pic 3 406/4 096 Mio | `6f08ef6` | 49097402980 |
| Installation répétée, sécurité HTTP, 0 OOM | `6f08ef6` | 49097402973 |
| Restauration | `6f08ef6` | 49097403040 |
| Banc des modèles et injections | `6f08ef6`, `7bbc02f` | 49097403043, 49097404890 |
| Banc avant correctif (échec attendu du 4B) | `851e47e` | 49091868735 |
| Témoin réseau : ancienne configuration refusée | `b85f37c` | 49093349980 |

Les latences varient d'un runner à l'autre : médiane RAG de 41 s puis 20,7 s. Elles ne prédisent pas celles du VPS.

## Retour arrière

- Chaque lot se retire par l'annulation de sa PR ; aucun n'ajoute de migration.
- Passerelle installée : `scripts/12-rollback.sh` remet l'image précédente sans toucher aux volumes. Données : [PRA.md](PRA.md).
- Dev Accelerator : `update --rollback`, sous Linux et Windows, dans [INSTALL.md](../dev-accelerator/INSTALL.md).

## Transfert Claude, Codex, Cursor

- Règles de propriété : [OWNERSHIP.md](OWNERSHIP.md). Décisions durables : [MEMORY.md](../dev-accelerator/MEMORY.md).
- `cursor-industrialisation/` appartient à Cursor ; l'infrastructure du VPS à Codex. Cette campagne n'y a pas touché.
- Avant une PR : `python3 dev-accelerator/guard.py`, puis `python3 dev-accelerator/lanes.py conflicts`.
- Les pilotes ne tournent que sur une branche `codex/d01-d12-candidat-*`, quel que soit l'agent.
- Aucun déploiement, aucune publication d'image, aucun changement sur Caddy, DNS ou pare-feu pendant la campagne.

## Prochaines actions

1. DSIG : choisir entre un serveur avec au moins 7 808 Mio disponibles pour `qwen3:4b`, et `qwen3:1.7b` limité au
   documentaire.
2. DSIG : fournir environ 50 documents guinéens consentis et annotés (G07, G08, G09, G12).
3. DSIG : autoriser une fenêtre sur le VPS pour G06, G20 et G22. C'est la seule voie vers le niveau 85.
4. DSIG : créer la clé de signature, choisir le premier client pilote, commander l'audit externe.
5. Agent : comparer la vitesse du moteur avec un cache à 0 et à 256 Mio, sur la même machine.
