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
