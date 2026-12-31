# Notes de version V5.1

## Nouveau

- Registre de quarantaine commun à Python, npm et MCP, avec les avis MAL-2026-22514 à 22517 et CVE-2026-81735.
- Inventaire des dépendances Python et recherche d'exposition.
- Lecture d'un paquet avant installation, sans l'exécuter.
- Lecture du code exécuté à l'import et essai isolé.
- Vérification de l'éditeur d'un serveur MCP.
- Garde d'authentification et contrôle d'exposition MCP.
- Inventaire des environnements Python, avec un script PowerShell 5.1 sans Python.
- Réponse à incident : gravité, preuves, plans, exercice.

## Changements visibles

- La porte MCP et `python install` refusent une dépendance en quarantaine, même avec une exception locale.
- Le crochet d'assistant, **s'il est installé**, refuse aussi ces installations. Si le
  fichier de `pip install -r` est introuvable, il demande l'accord d'une personne (Codex : refus).
- Une configuration MCP qui donne à la fois une adresse et une commande est refusée par la porte.
- `doctor` fait trois contrôles de plus.

Aucune commande antérieure n'a été retirée ni renommée. Retour arrière : annuler la fusion des PR V5.1 ; aucune donnée n'est
à migrer.
