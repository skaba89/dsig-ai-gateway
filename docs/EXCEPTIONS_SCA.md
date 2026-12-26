# Exceptions SCA (pip-audit) — registre daté

Une exception n'est admise que si **aucune version corrigée n'est publiée** et que le
code de la passerelle **n'atteint pas** la partie vulnérable. Chaque exception est
nominative (`--ignore-vuln <id>`, jamais d'ignore global), datée, et vérifiée par
`tests/security/test_exceptions_sca.py`, qui échoue dès que l'échéance est passée, que la
version épinglée change ou que le code se met à utiliser la partie vulnérable.

| Avis | Paquet | Gravité | Correctif publié | Échéance |
|---|---|---|---|---|
| GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940) | pillow 13.0.0 (app, et dépendance transitive de ml) | moyenne | aucun au 2026-12-25 (≤ 13.0.0 affectées) | 2027-01-22 |
| GHSA-fhjh-xqqj-cjf5 (CVE-2026-92786) | lightgbm 4.7.0 (ml) | haute | aucun au 2026-12-25 (≤ 4.7.0 affectées) | 2027-01-22 |

## GHSA-rr9w-vmjp-9cg9 — Pillow, division `INT32_MIN / -1` dans ImageMath

La faille (arrêt du processus par SIGFPE) exige qu'une application exécute une division
ou un modulo **ImageMath** sur des pixels de mode `I` venus d'un fichier non fiable (TIFF
forgé). La passerelle accepte bien des TIFF (`app/gateway/documents/validate.py`), mais
n'utilise que `Image` et `ImageOps` (`app/gateway/documents/extract.py`) ; aucun module de
`app/` ni de `ml/` n'importe `ImageMath`, et Pillow lui-même ne l'appelle depuis aucun autre
module (vérifié dans le paquet 13.0.0 : seul `PIL/ImageMath.py` référence `_imagingmath`).
Pire cas résiduel si un jour atteint : arrêt d'un processus, sans écriture mémoire.

## GHSA-fhjh-xqqj-cjf5 — LightGBM, écriture hors limites au calcul SHAP

La faille exige l'analyse d'un **modèle texte forgé** puis un calcul de contributions
(`pred_contrib`, SHAP). Le service ML n'entraîne que ses propres modèles sur les données
du tenant (`ml/dsig_ml/models.py`) et ne recharge que ses propres artefacts, vérifiés par
empreinte SHA-256 et par tenant avant chargement (`ml/dsig_ml/registry.py`). Aucun modèle
fourni par un client n'est accepté, et `pred_contrib` n'est appelé nulle part. Un attaquant
capable de remplacer un artefact signé disposerait déjà d'une exécution de code par
`joblib` : l'exception n'ajoute pas de surface.

## Levée

Dès qu'une version corrigée paraît : monter la version épinglée, retirer le
`--ignore-vuln` de `.github/workflows/ci.yml`, la ligne de ce tableau et le cas du test.
À l'échéance sans correctif : réexaminer (nouvelle date motivée, ou retrait de la
fonction concernée).
