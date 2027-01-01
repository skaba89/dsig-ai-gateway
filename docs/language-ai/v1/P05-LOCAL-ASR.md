# P05 — Reconnaissance vocale et contrôle de variante

`transcribe_local(registry, model_id, artifact_root, audio, locale, backend)` exige
la tâche ASR, la variante exacte et les gates LOAD/RUN du registre; taille et SHA-256
des artefacts sont vérifiés. L'entrée WAV PCM16 mono, 16-48 kHz, 30 secondes max,
est validée en mémoire; les entrées malformées sont rejetées avant le moteur.

Le backend doit retourner explicitement le texte, une variante détectée et un score
de langue fini dans [0, 1]. Une variante voisine, une confiance insuffisante (0,8
par défaut, seuil provisoire à calibrer), une transcription vide ou un résultat
tardif sont refusés. Ne pas déduire une langue du seul code de langue demandé.
La confiance du moteur n'est pas une preuve linguistique et ne qualifie aucune langue.

Pas de moteur par défaut ni de journalisation audio/texte, de téléchargement ou de
repli payant. Le futur backend de confiance aura besoin d'une capacité de détection
de langue prouvée; il sera exécuté sans réseau, secrets et dans un processus isolé
avec des artefacts en lecture seule. Ce lot ne met pas en œuvre ce lanceur ni
l'interruption forcée; le délai est transmis et contrôlé après retour.

Tests standard hors ligne:
`python -m unittest discover -s tests/unit -p test_language_asr_adapter.py`.

**NO-GO ASR/LID réel.** Les tests utilisent des trames PCM synthétiques et une
hypothèse factice; aucun score WER/CER ni de détection linguistique réel n'est produit.
Aucune route, clé ou production modifiée.
