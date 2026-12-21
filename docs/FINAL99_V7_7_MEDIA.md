# V77-11 et V77-12 — essais hors ligne

Base eca39c2. Rejouer depuis la racine avec les dépendances de développement,
Tesseract fra/eng et DejaVu Sans.

```bash
OMP_THREAD_LIMIT=1 python -m pytest -q tests/test_v77_media.py
```

Le workflow integration cible tests/integration. Lancer explicitement cette
commande pour inclure le test pixels. Sur le poste candidat, 8 tests réussis
en 1,75 s dont une extraction réelle Tesseract via le processus isolé V05.

| Objet | Statut | Limite de preuve |
|---|---|---|
| V77-11 | PARTIAL | Deux transcriptions simulées FR/EN, contrôle du minutage et aperçu d'aide sans exécution. STT, TTS, langues locales et commandes réelles NOT_EXECUTED. |
| V77-12 | PARTIAL | Un PNG de facture synthétique, deux lignes reconnues et somme GNF réconciliée en Decimal. Cinq rejets de tableaux ambigus ou incorrects. Aucun score de généralisation. |

Le prototype ne reçoit ni fichier externe ni requête réseau. Il ne valide
aucun paiement. Une erreur OCR cohérente avec la somme reste possible.
Exiger une relecture des pixels avant toute validation métier. Tester ensuite
formulaires, cellules fusionnées et scans dégradés sur corpus indépendant.

Conserver les jobs désactivés selon [les contrats](MULTIMODAL.md).
Pour la REC, réserver un seul worker CPU isolé, sans réseau, avec file bornée,
budget mémoire et délai maximal. Le gateway authentifie, vérifie le scope
et la propriété du document par tenant avant admission puis avant restitution.
Décompter les secondes audio ou pixels par tenant. Ne journaliser que durée,
code de résultat et identifiant opaque. Aucune transcription dans les alertes.
Valider licence commerciale de chaque moteur, poids et voix, empreinte et SBOM
avant installation. Mesurer WER, intelligibilité humaine, délai par seconde
audio et pic mémoire par langue avant décision. Aucun modèle ajouté.
