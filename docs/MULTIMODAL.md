# V08 (voix) et V09 (vision) — conception et critères d'activation

**État : interfaces et contrats uniquement. Aucun modèle téléchargé, aucun
service démarré.** L'API refuse les jobs `stt`, `tts`, `vision`
(`400 job_type_disabled`, test `test_disabled_types_refused`).

## Candidats (gratuits, usage commercial à confirmer modèle par modèle)

| Usage | Candidat | Licence déclarée | RAM estimée CPU | Remarque |
|---|---|---|---|---|
| STT | faster-whisper `small` (int8) | MIT (code et poids Whisper) | ~1 Go | français correct ; ~temps réel ×1-2 sur 2 vCPU (à mesurer) |
| STT léger | faster-whisper `base` (int8) | MIT | ~0,5 Go | qualité moindre |
| TTS | Piper + voix `fr_FR-*` | moteur GPL-3.0 (fork `piper1-gpl`) ; **licence propre à chaque voix** | ~0,1-0,2 Go | exécuter comme service séparé ; vérifier chaque voix |
| Vision | Moondream2 | Apache-2.0 | ~2-3 Go | légende/QA simple ; lent sur CPU |
| Vision | Qwen2.5-VL 3B | **Qwen Research (non commercial)** | — | **interdit** |
| Vision | Qwen2.5-VL 7B | Apache-2.0 | > 8 Go | **hors capacité du VPS actuel** |

Les estimations de RAM ci-dessus sont des ordres de grandeur publics, **non mesurés** ici.

## Critères d'activation (tous requis)

1. Licence du fichier de poids exact vérifiée et archivée (texte + date).
2. Mesure sur un environnement isolé de même gabarit que le VPS : RAM de pointe,
   latence p50/p95 sur 20 échantillons représentatifs, sans dégrader la RAM
   disponible des autres applications DSIG sous 3 Gio.
3. Service dans un conteneur dédié (profil Compose désactivé par défaut),
   `mem_limit`, `cpus`, non-root, read-only, réseau `private` seulement.
4. Handler worker V04 + payload validé par `contracts/multimodal.py`.
5. Retrait du type de `DISABLED_TYPES` dans une PR dédiée, avec rapport de mesure.

Sur le VPS actuel (6 vCPU, ~5,6 Gio disponibles partagés), seul un STT `base`/`small`
semble envisageable ; la vision locale relève d'un serveur dédié ou GPU (campagnes V11+).
