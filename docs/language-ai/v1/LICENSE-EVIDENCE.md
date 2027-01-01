# Licences : constats du 01/01/2027

Source de vérité : `ml/language_ai/data/models.json` (révision, empreinte et taille des poids).
Méthode : lecture des fiches publiques et de l'API Hugging Face. Aucun poids téléchargé.
Ces constats ne sont pas un avis juridique.

| Modèle | Tâche | Variante réelle | Licence constatée | Statut |
|---|---|---|---|---|
| MMS-TTS `sus`, `ful`, `mnk`, `kss`, `lom` | voix | `ful` générique, `mnk` mandinka, `kss` Kisi du Sud, `lom` Loma du Liberia | CC BY-NC 4.0 | bloqué |
| nllb-susu-v2 | traduction | `sus` | CC BY-NC 4.0, base NLLB identique | bloqué |
| mms-1b-pular-asr | reconnaissance | `fuf` | CC BY-NC 4.0, base MMS identique | bloqué |
| OmniVoice | voix | `fuf` | code Apache-2.0, **poids CC BY-NC** | bloqué |
| MADLAD-400 3B (q4k, 1,65 Go) | traduction | `sus` ; `ff` générique | Apache-2.0 ; données : `odc-by` et `CC-BY-4.0` annoncés ensemble | revue juridique |
| OmniASR CTC 1B v2 (3,9 Go) | reconnaissance | `sus` ; `ful`, `mnk`, `kss`, `lom`, `xpe` non équivalents | Apache-2.0 ; une partie des données non documentée ici | revue juridique |

**Aucun modèle de voix utilisable commercialement n'a été trouvé pour les six langues.**

- MMS-TTS `fuf`, `emk`, `kqs`, `gkp`, `tod` : pas de dépôt accessible.
- DEN AI (`mlamined-denai.hf.space`) : erreur 404. Ni poids ni droits constatés.
- Des copies d'OmniVoice affichent « Apache-2.0 ». La fiche d'origine dit le contraire pour les poids : elle prévaut.

## Données

| Corpus | Contenu | Licence | Limite |
|---|---|---|---|
| OpenSLR 106 | 10 083 énoncés, 49 locuteurs, français, maninka, pular, soussou | CC BY-SA 4.0 | reconnaissance, pas une voix |
| OpenSLR 105 | 17 090 extraits radio de 30 s, dont kissi, guerzé, toma | CC BY-SA 4.0 | non transcrit ; droits des voix radio non établis |
| WAXAL `fuf_tts` | pular fourni par AIMS Sénégal | CC BY-SA 4.0 | origine sénégalaise, variante à vérifier ; c'est un corpus, pas un modèle |

Le partage à l'identique (SA) peut s'étendre aux œuvres dérivées : question ouverte pour le juriste.

## Débloquer un modèle

1. Remplacer chaque `UNKNOWN` par une licence prouvée, avec l'URL et la date.
2. Renseigner la revue `legal` : auteur, date, preuve.
3. Pour publier : droits sur les sorties, puis revues `technical` et `linguistic`.

Convertir, quantifier ou affiner un modèle ne change pas sa licence.
