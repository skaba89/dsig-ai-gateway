# V23 — Extraction documentaire structurée

`POST /v1/documents/extract` conserve le scope `documents:write` et les
champs historiques des pages. Le champ facultatif `pages[].tables` contient
les tableaux extraits. Les SDK Python et TypeScript exposent le même contrat.
L'indexation RAG continue d'utiliser le texte des pages.

| Format | Restitution structurée |
|---|---|
| DOCX | Un tableau par tableau Word de premier niveau. Les cellules fusionnées reprennent la valeur de leur cellule d'origine aux positions couvertes. |
| XLSX | Un tableau nommé par feuille, avec conservation des lignes vides entre données. Les formules fournissent leur résultat mémorisé par le tableur. Une valeur sans résultat mémorisé est vide. |
| CSV | Un tableau pour un fichier UTF-8 de suffixe `.csv`. Détection de la virgule, du point-virgule et de la tabulation sur les premiers 8 192 caractères, avec virgule par défaut. Les champs cités et multilignes sont conservés. |
| PDF, PNG, JPEG, TIFF, texte | Texte natif ou OCR selon le document. |

Chaque tableau contient `rows`, une liste de lignes ordonnées. Les valeurs sont
des chaînes et les positions absentes sont `null`. Les fichiers XLSX se lisent
en lecture seule, sans charger les liens externes ni exécuter les formules.
Les signatures binaires et le décodage UTF-8 priment sur le nom du fichier.

L'extracteur limite les tableaux de chaque fichier à 200 000 positions, en
comptant les positions manquantes et au moins une position par ligne, et à
5 000 000 de caractères extraits des cellules. Le dépassement renvoie un
HTTP 422 avec le code `document_table_too_large` pour DOCX ou
`spreadsheet_too_large` pour XLSX et CSV. Un CSV mal formé renvoie
`invalid_csv`. Le précontrôle de taille du fichier, la politique de quotas et
les limites de l'extraction en processus isolé restent applicables.

## Corpus synthétique

Sept tests Tesseract lisent des documents générés à l'exécution, quatre PNG et
trois PDF image. La facture, le contrat, le bon de commande, le bon de
livraison, le DAO, l'attestation administrative et le tableau financier
contiennent chacun trois lignes de référence. La réussite exige les 21 lignes
attendues après normalisation des espaces et de la casse, avec une confiance
OCR moyenne d'au moins 60 par page. Le corpus contient des scans synthétiques
nets et mesure la restitution du texte. La classification, l'extraction
sémantique de champs et les performances sur documents métier restent à
qualifier.

Pour relever les latences par fichier et conserver les résultats JUnit sur un
environnement disposant de Tesseract, de `fra`, `eng` et d'une police
TrueType, exécuter cette commande à la racine.

```bash
python -m pytest -v --durations=0 -m integration -k synthetic_corpus \
  --junitxml=reports/v23-corpus.xml tests/integration/test_v05_ocr.py
```

## Analyse : type de document et champs proposés

`POST /v1/documents/analyze` (scope `documents:write`, une unité de quota
« document », même validation, même isolation et même limiteur que `/extract`)
renvoie l'extraction complète (`extraction`, tableaux compris) et une
**proposition** déterministe, sans modèle ni appel réseau :

- `kind` : `facture`, `devis` (pro forma compris), `bon_de_commande`, `dao`,
  `contrat`, `releve_bancaire` ou `autre` ; `kind_confidence` et `signals`
  (mots-clés ayant décidé) pour l'explicabilité.
- `fields` : `numero`, `date_document`, `date_echeance`, `date_limite_depot` (DAO),
  `montant_ht`, `tva`, `montant_ttc`, `devise`, `nif`, `rccm`. Dates en ISO,
  montants en chaîne décimale (jamais de flottant). Chaque champ porte sa page,
  sa ligne source et une confiance **de règle** (90 / 70 / 50). Les montants ne
  sont proposés que pour les types commerciaux (facture, devis, bon de commande,
  contrat).
- Règle des montants : le **premier** montant après l'étiquette, dans la partie
  utile de la ligne (coupée à « (dont… », « page », « réf. », une autre étiquette).
  Signe `-` ou parenthèses comptables conservés (avoirs, motif `montant_negatif`).
  Plusieurs montants restants, ou une virgule suivie de trois chiffres (`1,500` :
  millier ou 1,5 ?) : confiance 70 et motif `montant_ambigu:<champ>`.
- `checks` : HT + TVA = TTC (à 1 unité près), taux de TVA plausible, échéance
  postérieure au document.
- `review_reasons` : type non reconnu, champ obligatoire manquant, contrôle échoué,
  montant ambigu ou négatif, confiance OCR < 60, champ à confiance réduite. Liste vide = rien à signaler.

Les routes documentaires relisent jusqu’à douze lignes critiques par document
scanné. Tesseract examine chaque recadrage avec contraste normalisé, une
segmentation sur une ligne et, pour les petites lignes, un agrandissement
borné. Le résultat primaire reste dans `pages[].text`. Les vérifications
figurent dans `line_checks` et dans les champs analysés avec leur origine, leur
méthode et leur confiance OCR. Une lecture incompatible ou indisponible
déclenche un motif de relecture. Le mécanisme conserve les valeurs observées
et l’original reste conservé par l’application.

La passerelle produit des propositions soumises à validation humaine.
Pour Kora, `invoice_review` (SDK, V26) reste le parcours de brouillon comptable ;
`analyze` sert au tri et au pré-remplissage côté serveur pour toutes les
applications (le SDK expose `analyze` en Python et en TypeScript).

### Mesure (`tests/doc_eval`, workflow `doc-eval`)

Corpus synthétique annoté : 14 gabarits × 3 instances = 42 documents, 138 champs
attendus, rendus en PDF texte, DOCX et scans PNG (200 dpi, une page sur deux
inclinée de 0,4°) lus par Tesseract réel. Seuils fixés avant la première mesure :
type ≥ 0,95 et F1 champs ≥ 0,95 pour le numérique ; type ≥ 0,90 et F1 ≥ 0,85 pour
les scans. Résultats et erreurs : artefact `doc-eval-report` de la CI.

**Limite.** Les gabarits et les règles ont le même auteur : le score numérique
(1,00 en local) mesure la non-régression, pas la généralisation. La robustesse à
l'OCR est mesurée par les scans ; la qualité sur documents réels exige un corpus
DSIG annoté, ce qu'aucun test du dépôt ne remplace.

### Corpus D06

`tests/doc_eval/document_safety.json` contient des références synthétiques
annotées séparément des gabarits V23. La calibration et la validation ont
leurs propres documents. Les cas de validation couvrent les chiffres voisins,
les séparateurs décimaux, le contraste réduit, le bruit, la rotation, les
factures GNF, EUR et multidevises, les pages et dates contradictoires, les DAO
et les pièces manquantes. La validation applique les seuils versionnés dans
le fichier et produit un rapport avec empreintes des scans, du corpus et de la
police. Les pics RSS du processus de mesure et de ses enfants sont relevés
séparément sous Linux.

Les scans D06 sont synthétiques. Le cas dont le défaut historique a été
signalé pour la PR #82 nécessite la conservation du scan original pour être
rejoué à l’identique.
