# Design system technique

Jetons : `templates/design/tokens.json`. Feuille : `templates/design/components.css`.

Couleurs : violet `#4C1D95` sur blanc en mode clair, violet clair `#E9D5FF` sur `#121212` en mode sombre, gris neutres pour le texte atténué. Le contraste texte/fond vise 4,5:1 et le violet/fond au moins 3:1. Le test `validate_tokens` échoue sinon.

Composants de base : tableau, filtre, recherche, statut, alerte, historique, rapport, navigation, erreur, validation, indicateur. Deux thèmes, largeur réduite sous 640 px, aucun emoji.

Ces classes ne remplacent pas les composants shadcn d'Academy Guinéenne. Aucun dépôt d'interface n'est modifié.
