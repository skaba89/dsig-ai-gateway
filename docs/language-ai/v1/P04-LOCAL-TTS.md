# P04 — Interface de synthèse vocale locale désactivée

`synthesize_local(registry, model_id, artifact_root, text, locale, backend)` exige
le registre LOAD puis RUN, la tâche TTS, une variante exacte, les droits de voix,
les poids épinglés puis le contrôle des fichiers. Aucun moteur par défaut, aucun
téléchargement ni repli vers le français. L'audio candidat en mémoire est limité
à 30 secondes, WAV PCM16 mono de 16 à 48 kHz; le contrôle acoustique existant
rejette silence dominant, écrêtage, WAV tronqué et format incompatible.

Le résultat n'est pas publiable par ce seul appel; le futur générateur vérifie
PUBLISH (droits des sorties, validation technique et linguistique). Aucun fichier
audio candidat n'est commité, aucun utilisateur ni production modifiés.

Le backend est du code de confiance choisi par l'opérateur, non fourni par le dépôt
de poids. Il devra fonctionner dans un processus isolé sans accès réseau, secrets
ou écritures sur les artefacts; ce lot ne fournit pas ce lanceur ni l'interruption
forcée. Il transmet le délai et rejette un résultat tardif.

Tests standard hors ligne:
`python -m unittest discover -s tests/unit -p test_language_tts_adapter.py`.

**NO-GO voix réelle et commerciale.** Les tests fabriquent en mémoire des trames
PCM synthétiques pour vérifier l'intégrité technique, jamais une voix ni une phrase.
