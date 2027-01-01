# P03 — Traducteur local désactivé

`ml/language_ai/translation_adapter.py` fournit `translate_local(registry, model_id,
artifact_root, text, target_locale, backend)`, limité au français vers une variante
exacte. L'appel exige les gates LOAD puis RUN et vérifie les tailles et SHA-256 des
artefacts épinglés avant d'invoquer le backend. Aucun substitut de dialecte, aucune
API distante, aucun téléchargement; l'adaptateur ne fournit aucun backend par défaut.
Il rejette aussi les nombres, placeholders ou termes critiques altérés (avec le
lexique approuvé passé par l'appelant).

Le résultat inclut la révision et le temps écoulé, jamais une qualification
linguistique. Aucune route, configuration, activation, clé ou SDK modifié.

Le futur moteur sera codé séparément, choisi après preuve de licence et installé
localement en lecture seule, sans réseau ni identifiants. Le modèle ou son dépôt
ne peuvent pas fournir le code Python du backend. Le délai est transmis au backend
de confiance et vérifié après retour; son interruption forcée exige un processus
isolé, non inclus ici. Échec fermé avant tout appel si le registre n'autorise pas
la tâche ou si les artefacts ne sont pas vérifiés.

Tests hors ligne, Python standard (pas d'installation nécessaire):
`python -m unittest discover -s tests/unit -p test_language_translation_adapter.py`.

**NO-GO modèle réel, pilote commercial et publication.** Les tests exécutent
l'adaptateur, pas un modèle réel; ils ne mesurent aucune qualité de traduction.
