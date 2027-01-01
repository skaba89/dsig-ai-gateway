# P10 — pistes locales Soussou et Pular (01/01/2027)

Revue documentaire des fiches publiques uniquement. Aucun téléchargement de poids,
aucune exécution, aucun contact ni acceptation de conditions d'accès. Ne modifie
pas le registre d'autorisation; les verdicts ci-dessous sont des prérequis, pas un avis juridique.

| Piste | Constat | Décision DSIG |
|---|---|---|
| Dasuperhub/DA | Modèle GGUF Soussou/FR/EN, 0,6B, quantifié 4 bits, fiche Apache-2.0; dérivé Qwen3-0.6B (base Apache-2.0). | REVIEW_REQUIRED : droits et provenance des exemples personnalisés et textes bibliques; révision précise et SHA256; évaluation indépendante. Aucun run. |
| strackcrafter/pular-conakry-test | 20 énoncés spontanés fuf, 99 s, un locuteur, fiche CC-BY-4.0 et consentement à la publication déclaré. | REVIEW_REQUIRED dataset d'évaluation ASR, pas un modèle ni une voix TTS. Figer révision et droits d'évaluation, attribution, vérifier séparation entraînement/test et orthographe. |
| Sunbird/SunflowerASR-51-african-languages | Fiche Apache-2.0; Whisper large-v3 adapté, Fulani générique, accès aux poids soumis à conditions. | REVIEW_REQUIRED, aucune équivalence fuf présumée; revue des données/conditions et test exact de variante. |
| hik63382/TTS-Multi_language_High_Quality | Fiche Apache-2.0 mentionne OmniVoice et fuf; fiche originale OmniVoice distingue code Apache-2.0 et poids CC-BY-NC. | BLOCKED jusqu'à preuve de provenance indépendante et droit commercial sur les poids/données. Ne pas contourner via copie. |

Sources :
- https://huggingface.co/Dasuperhub/DA
- https://huggingface.co/Qwen/Qwen3-0.6B
- https://huggingface.co/datasets/strackcrafter/pular-conakry-test
- https://huggingface.co/Sunbird/SunflowerASR-51-african-languages
- https://huggingface.co/hik63382/TTS-Multi_language_High_Quality
- https://huggingface.co/k2-fsa/OmniVoice

## Priorité recommandée
DA en premier pour le texte Soussou, seulement après revue documentaire complète.
Le corpus Pular de Conakry est intéressant pour mesurer la parole spontanée, pas pour
généraliser à la population (une voix) ni pour construire/imiter sa voix.
Les scores publiés ne sont pas des mesures DSIG; ne pas les intégrer comme PASS.
Les références routières doivent être indépendantes des données de fine-tuning.

## Demande de pièces à préparer (non envoyée)
Pour chaque propriétaire : identifiant de révision immuable, SHA256 de chaque
artefact, licence des poids et base, provenance et licences de chaque source
de données, autorisations des sorties/distribution, éventuelles conditions et
restrictions, version/dialecte exacts et méthode de validation.
Pour DA : clarification des droits de la traduction biblique et des paires
personnalisées; liste des sources, exclusions et jeux de test.
Pour le corpus fuf : portée du consentement (évaluation ASR), attribution,
révision, conditions de conservation/réutilisation, exclusion de clonage vocal.

## Gate
Aucun modèle n'est passé à APPROVED; aucun corpus n'est importé. Une fois les
preuves et la revue validées, exécuter le benchmark existant sur artefacts
locaux vérifiés et environnement isolé. Huit lots existants inchangés.
