# Régression Git et worktrees (P21 à P24)

## Corpus

Dépôts réels créés dans un dossier temporaire dont le nom contient des espaces, une apostrophe et des accents :
branches, commits, fichiers modifiés et non suivis, worktrees, sous-module, clone partiel, conflit, dépôt distant local.
La configuration Git du compte est écartée. Aucun dépôt réel n'est touché.

| Opération | Vérifié |
|---|---|
| status, diff, log, show, add, commit, checkout, switch, reset (soft et mixte) | contenu et état après chaque étape |
| merge en conflit puis abandon | état UU, fichier restauré |
| clone, fetch, push, sous-module, clone partiel | contre un dépôt distant local |
| échec réseau avec jeton factice dans l'URL | sortie masquée |

## Garde des worktrees

```sh
cd dev-accelerator
python -m devsec.worktree list --root DEPOT
python -m devsec.worktree claim CHEMIN --agent claude --lot P23 --root DEPOT
python -m devsec.worktree overlaps --base origin/main --root DEPOT
python -m devsec.worktree check CHEMIN --agent claude --root DEPOT
```

Codes : 0 conforme, 1 constat bloquant, 2 erreur. Les réservations sont des fichiers créés de façon exclusive dans
`.git/dsig-claims`. Elles ne sont ni enregistrées ni publiées.

`check` bloque si le worktree est inconnu, principal, réservé par un autre, sans propriétaire, verrouillé, absent,
modifié, occupé par un processus (Linux), au milieu d'une opération Git, avec des commits détachés, des sous-modules, ou un
lien, une jonction ou un montage vers l'extérieur. Il ne supprime jamais rien et ne casse jamais un verrou abandonné.

## Défaut corrigé

`lanes.py` laissait Git écrire ses erreurs brutes, donc un éventuel identifiant d'URL. Elles sont maintenant masquées.
Le test `test_lanes_masks_git_errors` couvre ce cas.

## Limites

La réservation est coopérative : elle n'empêche pas un agent qui ignore l'outil. La détection de processus n'existe pas
sous Windows ; elle y est annoncée comme non vérifiée. La jonction réelle est testée seulement sous Windows.
