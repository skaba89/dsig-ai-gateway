# Vérification locale du contrat des huit SaaS

Depuis la racine du dépôt, avec les dépendances de développement installées, exécuter `python -m pytest -q tests/test_v78_saas.py`.

Chaque produit de la matrice V7.7 active son drapeau dans le processus de test. Le SDK Python appelle les véritables routes FastAPI en mémoire. Deux tenants soumettent un lot synthétique sous la même clé d’idempotence. Le premier obtient un identifiant stable au rejeu et le second un identifiant distinct. Les refus 401, 403 et 404 portent un identifiant de corrélation. Une tentative d’annulation inter-tenant laisse le travail en attente. L’annulation autorisée reste visible après une indisponibilité simulée de la file et le passage en mode manuel.

Le scénario commun ne lance aucun traitement métier. Les clés sont temporaires, la file utilise fakeredis et Ollama ne reçoit aucune requête. Le test vérifie l’intégration du SDK et du Gateway. Les huit recettes E2E restent NOT_EXECUTED jusqu’à validation des parcours propres à chaque application dans une DEMO ou REC autorisée.
