# Audit des sessions d'assistants

`dsig.py agents sessions audit --root PROJET --utilisateur` lit les journaux locaux et rend des **métadonnées**.
Aucun prompt, aucune commande, aucun chemin et aucun résultat ne figure dans le rapport.
Format : [AGENT-SESSION-SCHEMA.json](AGENT-SESSION-SCHEMA.json).

| Assistant | Source | État |
|---|---|---|
| Claude Code | `~/.claude/projects/**/*.jsonl`, sous-agents compris ([documentation](https://code.claude.com/docs/en/data-usage)) | pris en charge, essayé sur 2.1.358 |
| Codex | `~/.codex/sessions/**/*.jsonl` | pris en charge, essayé sur 0.180.0 ; format **non documenté**, il peut changer |
| Cursor | emplacement et format non documentés | NOT_SUPPORTED |

## Protections

- Le compte n'est lu que si `--utilisateur` est donné. Une session d'un autre dossier est écartée sans être citée.
- Session, projet, worktree et branche sont remplacés par des alias, différents à chaque exécution.
- Le rapport repasse par le masquage V4.8. Si le contrôle échoue, rien n'est rendu.
- Fichiers créés en lecture pour leur seul propriétaire sous Linux, 2 000 événements au plus.
- `purge DOSSIER --jours 30` liste les rapports expirés, `--write` les supprime. Les autres fichiers sont ignorés.
- Le rapport n'est pas rejouable : il ne contient rien à exécuter.

## Signaux

Bloquants : action destructrice, téléchargement exécuté, accès à des secrets, contournement de protection, écriture
hors périmètre, chemin interdit, permissions illimitées. À vérifier : lecture hors périmètre, serveur MCP ou skill non
approuvé, transfert externe, changement de branche, commande identique cinq fois, fichier ou variable téléchargé puis
exécuté, même par une commande suivante de la session.

**Ce sont des signaux, pas des preuves.** L'analyse porte sur le texte des commandes : `rm -rf` sur un dossier
temporaire est signalé ; une commande cachée dans un script peut échapper. Un humain relit.

## Limites

- Un chemin interdit est reconnu derrière un motif (`sec*`, `{a,b}`, `**/sec*`) ou après un `cd` de la même commande.
  Un `*` seul n'est pas signalé : `ls *` le serait à chaque fois. Un chemin composé avec une variable échappe.
- Un fichier téléchargé puis renommé, extrait d'une archive ou passé par un tube (`cat f | sh`) échappe.
- Le nombre de demandes d'autorisation n'est pas journalisé : NON_DISPONIBLE. Seuls les refus sont visibles.
- Le volume inclut les jetons relus depuis le cache ; ce n'est pas un coût.
- L'audit est rétrospectif. Il ne bloque rien ; le crochet Git V4.8 reste le seul contrôle avant exécution.
