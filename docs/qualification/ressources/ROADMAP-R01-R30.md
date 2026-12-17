# Campagne R01–R30 : ressources, images, IA CPU, Dev Accelerator

Démarrée le 17 décembre 2026 sur `main` `fe1ecf6`. Les mesures du VPS sont conservées
hors du dépôt public ; seuls les outils, politiques et verdicts sont publiés ici.

## Décision

| Question | Verdict | Motif |
|---|---|---|
| Fusionner les outils de ce lot | GO après CI verte | lecture seule, testés (13 tests ajoutés, 139 tests `tests/qualification` verts en local) |
| Nouveau déploiement sur le VPS | **NO-GO sans accord écrit** | gate de capacité au niveau CRITIQUE (occupation > 85 %, réserve cible non tenue) ; swap plein |
| Nettoyage | à présenter, rien d'exécuté | liste exacte produite hors dépôt ; chaque suppression attend un accord explicite |
| Production globale DSIG AI Gateway | NO-GO (inchangé depuis G30) | voir [GO-NO-GO](../../GO-NO-GO.md) |

Score de maturité : **66/100, inchangé** ([MATURITY](../../MATURITY.md)). Ce lot apporte des
outils et une politique ; aucun gain disque n'a encore été obtenu, aucune restauration
réelle n'a été faite sur le VPS : rien ne justifie un point de plus.

## Feuille de route

| # | Chantier | État | Preuve ou suite |
|---|---|---|---|
| R01 | Inventaire disque par application | fait | `disk_audit.sh` ; rapport hors dépôt |
| R02 | Images, conteneurs, dépendances | fait | `cleanup_plan.py collect` |
| R03 | Caches de construction inutilisés | fait | classé EXTERNALISER ; purge globale interdite |
| R04 | Sauvegardes locales et rétention | politique écrite | [BACKUP-RETENTION-POLICY](BACKUP-RETENTION-POLICY.md) ; inventaire nominatif à faire avec chaque propriétaire |
| R05 | Modèles Ollama et embeddings | fait | [MODEL-STORAGE-INVENTORY](MODEL-STORAGE-INVENTORY.md) : aucune duplication |
| R06 | Rapport de nettoyage, gains et risques | fait (simulation) | [SAFE-CLEANUP-PLAN](SAFE-CLEANUP-PLAN.md) ; liste exacte hors dépôt |
| R07 | Dockerfiles multi-étapes | analysé | gain faible pour la passerelle ; épinglage par empreinte proposé |
| R08 | Dépendances de dev hors runtime | déjà fait | `pip` retiré de l'image |
| R09 | `.dockerignore` | proposé | PR séparée sur `app/` (propriétaire : fondation) |
| R10 | Mutualisation des couches | proposé | base Python commune épinglée ; autres dépôts |
| R11 | Constructions en CI | prêt | `release.yml` ; le VPS doit seulement tirer par empreinte |
| R12 | Rétention GHCR | politique écrite | 10 versions signées + versions déployées |
| R13 | Modèles réellement utilisés | fait | un modèle de génération en service |
| R14 | Banc Qwen3 | existant (G04) | aucun nouveau banc : VPS sous la réserve mémoire |
| R15 | Taille modèle et contexte | piste | image Ollama CPU seul, à qualifier sur runner |
| R16 | Admission mémoire, CPU, disque | fait | `vps_guard.py` (mémoire) + `capacity_gate.py` (disque) |
| R17 | Mutualisation RAG, OCR, embeddings | constat | une instance Ollama partagée ; pas de second moteur |
| R18 | Téléchargement et rétention des modèles | politique écrite | liste blanche, aucun `pull` automatique |
| R19 | Registre des skills | constat | catalogue existant, aucun doublon ajouté |
| R20 | Context Engine | existant (G13) | — |
| R21 | Coordination Claude, Codex, Cursor | existant (G14) | Cursor non essayé |
| R22 | Reprise sûre des agents | règles écrites | [DEV-ACCELERATOR-V3](DEV-ACCELERATOR-V3.md) |
| R23 | Garde, plugins, MCP | registre écrit | connecteurs du compte disponibles sur le VPS : à restreindre |
| R24 | Mesures de productivité | non mesurable | aucune source de jetons exploitable |
| R25 | Rotation des journaux Docker | proposé | `logging:` par compose ; ne pas toucher `daemon.json` |
| R26 | Sauvegardes vers B2 | existant (V18) | chiffrement et clé limitée à vérifier |
| R27 | Restauration réelle isolée | **non fait** | accord DSIG et espace disque requis |
| R28 | Surveillance et alertes | fait | `vps_guard.py` + gate ; seuils Prometheus à aligner (V17) |
| R29 | Gate de capacité | fait | [DISK-CAPACITY-GATE](DISK-CAPACITY-GATE.md) |
| R30 | Qualification, maturité, GO/NO-GO | fait | ce document |

## Dépendances et parallélisation

Les lots qui touchent des fichiers d'autres propriétaires sont des PR séparées, ouvertes
une à une : R09/R07 (`app/`, fondation), R25 (un compose par application, dépôts SaaS),
R28 (`deploy/observability/alerts.yml`, V17), R12 (`.github/workflows/`, sécurité).
Aucun ne touche les fichiers de la PR Codex #117 (G23). Les opérations sur le VPS
(nettoyage, restauration, déploiement) sont séquentielles et soumises à accord.
