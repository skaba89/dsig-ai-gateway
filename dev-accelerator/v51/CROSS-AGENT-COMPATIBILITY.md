# Claude Code, Codex et Cursor

| Contrôle | Claude Code | Codex | Cursor |
|---|---|---|---|
| Configurations MCP lues | oui | oui | oui |
| Réponse du crochet conforme au format documenté | testé | testé | testé |
| Programme réel présent dans la campagne | 2.1.358, version lue seulement | absent | absent |
| Crochet déclenché par une vraie session | NOT_TESTED | NOT_TESTED | NOT_TESTED |

Aucune configuration d'assistant n'a été modifiée. Les contrôles s'exécutent par la même commande Python pour les trois ;
seule la forme de la réponse du crochet change.

Pour finir la qualification : une personne installe le crochet sur un poste d'essai, puis demande à chaque assistant
d'installer un paquet de la quarantaine. **Le crochet doit refuser avant toute exécution.** Utiliser une entrée fictive
ajoutée au registre, jamais un vrai paquet malveillant.
