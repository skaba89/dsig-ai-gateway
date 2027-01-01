# Banc d'essai : méthode

État au 01/01/2027 : **aucun modèle mesuré**. Seul le moteur `fixture`, qui recopie sa source, est livré.
Un passage réussi prouve le banc, pas une langue : le rapport répond `NOT_RUN` / `fixture_only`.

```
cd ml
python -m language_ai.bench preflight
python -m language_ai.bench run --locale sus-Latn --out reports/essai.jsonl
python -m language_ai.bench report --out reports/essai.jsonl
```

Ces commandes, une par ligne, conviennent aussi à PowerShell 5.1 (**non essayé sous Windows**).
Codes de sortie : 0 terminé, 1 échec technique, 2 mauvais usage, 3 bloqué, 130 interrompu.
`budget_exhausted` renvoie 3 : relancer la même commande reprend où le passage s'est arrêté.

## Corpus

`ml/language_ai/data/corpus_fr.jsonl` : 60 phrases françaises écrites pour ce projet. Ce ne sont ni des
questions d'examen, ni des règles guinéennes. **Aucune référence dans les six langues** : chaque résultat
porte `UNVERIFIED_LANGUAGE`. Une référence n'est acceptée qu'avec un relecteur nommé (`approved_by`).
La collecte humaine suit le [kit existant](../../languages/README.md).

## Mesures

| Mesure | Règle |
|---|---|
| Erreurs critiques | nombres, variables, termes obligatoires ou interdits. Une seule bloque, quelle que soit la moyenne |
| chrF++ | implémentation interne, pour comparer deux passages de ce banc seulement |
| WER, CER | NFC, minuscules, sans ponctuation ; lettres ɓ ɗ ŋ ɲ ɛ ɔ et accents conservés |
| Audio | décodage complet, durée, fréquence, saturation, silence. Rien sur la prononciation |
| Temps | médiane et p95 par cas, trois répétitions par défaut |

Limites : les nombres écrits en lettres ne sont pas comparés. Le délai est transmis au moteur, qui doit
l'appliquer ; le banc constate ensuite le dépassement mais n'arrête pas un moteur bloqué. Mémoire de
pointe et facteur temps réel viendront avec le premier moteur réel.

## Verdicts

Le banc ne peut pas attribuer `LANGUAGE_PASS` ni `RELEASE_APPROVED` : ils exigent des personnes.
Son meilleur verdict est `LANGUAGE_REVIEW_REQUIRED`. Les résultats ne contiennent pas les textes produits.
