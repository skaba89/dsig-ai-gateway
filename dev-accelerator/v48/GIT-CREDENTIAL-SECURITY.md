# Identifiants Git (P01 à P04)

Aucun identifiant ne doit figurer dans une URL Git, une configuration ou une commande. L'authentification passe par
Git Credential Manager, `gh auth`, une clé SSH protégée ou un jeton de CI éphémère non persistant.

```sh
cd dev-accelerator
python -m devsec.gitcred audit CHEMIN              # JSON, code 1 si non conforme
python -m devsec.gitcred audit CHEMIN --markdown
python -m devsec.gitcred run -- fetch origin       # depuis le dépôt : Git contrôlé, sorties masquées
```

L'audit lit par Git les portées système, globale, locale et worktree avec leurs inclusions, `.gitmodules`, la
configuration des sous-modules, `FETCH_HEAD` et le journal de HEAD. Il ne montre jamais une URL brute.

| Constat | Gravité |
|---|---|
| Utilisateur, mot de passe, requête, fragment ou identifiant encodé dans une URL HTTP | bloquant |
| Mot de passe dans une URL SSH (un nom seul est accepté) | bloquant |
| Même chose dans `insteadOf`, `pushurl`, un mandataire ou un sous-module | bloquant |
| `http.*.extraheader` d'authentification, secret dans un assistant ou une autre clé | bloquant |
| Assistant `store`, qui garde les identifiants en clair | à vérifier |

`run` refuse les opérations réseau d'un dépôt non conforme, un identifiant dans la commande, la publication forcée,
`reset --hard`, `clean -f` et les autres pertes de travail. Une lecture ne déclenche aucun téléchargement paresseux
avec Git 2.45 ou plus récent. Avec un Git plus ancien, seul le masquage protège.

## Remédiation, à faire par le propriétaire du dépôt

1. Révoquer l'identifiant chez son émetteur. Le retirer de l'URL ne suffit pas.
2. Remplacer l'URL : `git remote set-url origin https://github.com/ORG/DEPOT.git`.
3. Se connecter avec un assistant approuvé, puis relancer l'audit.
4. Chercher les copies : journaux de CI, transcriptions d'assistants, sauvegardes, autres clones.

L'outil ne modifie aucune configuration et ne révoque rien.

## Limites

Un appel direct à `git` ne passe pas par ce contrôle, sauf si un crochet d'assistant l'impose (PR-08). Le contenu
exécuté par un assistant d'identification n'est pas analysé au-delà de sa ligne de configuration.
