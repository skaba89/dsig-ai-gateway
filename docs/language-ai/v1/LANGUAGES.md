# Langues et variantes

Codes proposés, **aucun n'est confirmé par un linguiste**. Source : `ml/language_ai/data/languages.json`.

| Langue | Code retenu | À ne pas confondre avec | Code actuel de CodeRoute |
|---|---|---|---|
| soussou | `sus` | | `sus` |
| pular du Fouta-Djalon | `fuf` | `ful`, `ff`, `fuc` | `ff` |
| maninka de Guinée | `emk` (à préciser) | `mnk` mandinka, `bam`, `man`, `mlq` | `man` |
| kissi du Nord | `kqs` | `kss` Kisi du Sud | **`kss`** |
| guerzé (Kpelle de Guinée) | `gkp` | `kpe`, `xpe` | `gkp` |
| toma | `tod` | `lom` Loma du Liberia | **`lom`** |

Alphabet latin seulement. N'ko et adlam ne sont pas évalués.

Une demande pour `fuf-Latn` n'est jamais servie par un modèle `ful`. Le contrôle répond
`locale_not_exact` ou `unsupported_locale`, sans repli. Les codes `kss` et `lom` de CodeRoute
désignent d'autres variantes ; les corriger touche l'interface et les données, donc une PR séparée.
