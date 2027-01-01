# Phase 2 / P01 — Pistes et revue de licences (01/01/2027)

Inventaire complémentaire, **hors registre d'exécution**. Aucun téléchargement, aucun poids chargé,
aucune approbation juridique, technique ou linguistique. Une licence déclarée ne suffit pas.
Le registre L01 existant reste seul responsable des décisions d'acquisition, d'exécution et de publication.

```sh
cd ml
python -m language_ai.candidate_evidence
```

Pistes nouvelles vérifiées sur les fiches primaires :
- [Google Smol](https://huggingface.co/datasets/google/smol/blob/main/README.md) : CC BY 4.0 indiqué,
  soussou, corpus anglais-soussou et lexique, pas de modèle ni de français routier.
- [SimbaBench](https://huggingface.co/datasets/UBC-NLP/SimbaBench_dataset/blob/main/README.md) :
  CC BY 4.0 indiqué ; splits de test ASR soussou et pular. Vérifier la provenance par sous-ensemble,
  car Nicolingua (CC BY-SA 4.0) est cité parmi les sources. Aucun test téléchargé.
- [Simba-SLID-49](https://huggingface.co/UBC-NLP/Simba-SLID-49) : CC BY 4.0 indiqué, HuBERT,
  identification parlée soussou et pular ; base, données, variantes et empreintes restent à examiner.
- [Simba-S](https://huggingface.co/UBC-NLP/Simba-S) et [Simba-M](https://huggingface.co/UBC-NLP/Simba-M) :
  les bases [SeamlessM4T v2](https://huggingface.co/facebook/seamless-m4t-v2-large) et
  [MMS](https://huggingface.co/facebook/mms-1b-all) sont non commerciales, malgré les licences déclarées
  des modèles dérivés. Aucune variante exacte des six langues n'est démontrée par leur liste ASR.
- [SLR105](https://www.openslr.org/105/) et [SLR106](https://www.openslr.org/106/) : les pistes radio
  et parole transcrite existantes restent bloquées jusqu'à revue des droits et des variantes.

Les noms de corpus ne valident pas automatiquement les codes ISO exacts ; fuc, mlq et bam ne remplacent
pas fuf, emk. Le corpus SLR105 comporte des tiers et de la musique : ne pas le réutiliser pour produire
des voix sans droits établis. Les fiches sont consultées en lecture seule à la date ci-dessus ; elles
ne sont pas épinglées au niveau des poids, donc aucune acquisition permise.

## Avant une promotion dans le registre L01

Épingler révision immuable et empreinte SHA-256 de chaque fichier, documenter chaque licence amont
et droits des voix/sorties, vérifier les formats sûrs, attribution et conditions de partage, obtenir revue
humaine compétente puis preuves linguistiques indépendantes. Pour un corpus d'évaluation, vérifier
la séparation avec l'entraînement du modèle et enregistrer la provenance par échantillon.

**Verdict : 0 nouveau modèle commercialement autorisé.** Pas de TTS commercial pour les six variantes.
