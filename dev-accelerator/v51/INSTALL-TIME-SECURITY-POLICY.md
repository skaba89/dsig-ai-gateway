# Installation d'un paquet Python

**Installer, c'est exécuter.** Mesuré avec pip et des paquets fictifs, réseau coupé (`packages qualify`) :

| Action | Résultat observé |
|---|---|
| `pip install --dry-run` d'une archive source | le code de l'archive s'exécute |
| `pip download` d'une archive source | le code s'exécute |
| `--only-binary :all:` | archive source refusée, aucun code exécuté |
| empreinte différente avec `--require-hashes` | installation refusée |
| wheel verrouillé | installé sans exécuter de code |
| wheel contenant un `.pth` avec `import` | le code s'exécute au démarrage suivant de Python |

## Règle

1. Lire l'archive : `packages inspect FICHIER --sha256 EMPREINTE`. Rien n'est extrait ni exécuté.
2. Lire le plan : `dependencies plan requirements.txt`. Il ne contient aucune commande à lancer.
3. Faire approuver par une personne.
4. Installer dans un environnement neuf avec `--require-hashes --only-binary :all: --no-deps`, jamais en administrateur.

Une archive source n'est admise qu'après relecture de son moteur de construction.

## Où le contrôle s'applique

- `python install` du Dev Accelerator ;
- la porte MCP ;
- les commandes d'un assistant si une personne a installé le crochet `hook` : `pip`, `uv`, `uvx`, `pipx`, `poetry`, `pdm`,
  `npm`, `npx` et leurs équivalents, fichiers `-r` compris.

Si un fichier `-r` est introuvable ou illisible, la quarantaine n'est pas vérifiable : Claude Code et Cursor demandent
l'accord d'une personne, Codex refuse.

**Une installation lancée à la main ou par un script n'est pas interceptée.** Le crochet n'est jamais installé
automatiquement.
