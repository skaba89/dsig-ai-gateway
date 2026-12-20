# FINAL99 V7.5 — exécution et décision

Le lanceur commité `scripts/dsig_phase8b_qualification_v7.sh` reste la référence.
Ne pas l'exécuter sur OVH. Sur Contabo, utiliser le SHA complet d'une révision
fusionnée et approuvée, pas une branche mouvante. Aucun téléchargement de
modèle ; `ALLOW_PULL=0` par défaut. Ne pas changer le SHA production attendu
pour contourner un arrêt de sécurité.

## Préparer puis lancer

Depuis un répertoire de travail distinct de la production, avec le dépôt
candidat déjà récupéré et vérifié :

```bash
SHA="$(git rev-parse HEAD)"
git diff --exit-code
bash -n scripts/dsig_phase8b_qualification_v7.sh
ALLOW_PULL=0 bash scripts/dsig_phase8b_qualification_v7.sh --sha "$SHA" --stage all
```

Conserver le chemin de rapport affiché. Pour reprendre une étape, fournir le
même SHA complet et le même chemin absolu de rapport avec `--report` et
`--stage`. Les preuves statiques/réelles ne sont pas interchangeables.
Ne pas reprendre une campagne sur un autre commit.

## Matrice de décision

- CI verte : validation du code et des tests automatisés, pas qualification VPS.
- Multimodel MEASURED : mesures techniques complètes, pas exactitude métier.
- BGE-M3 : évaluation de recherche sémantique distincte de la génération.
- GSP : parcours réel en instance synthétique autorisée, pas production.
- SaaS : vérifier contrat, refus, quotas, isolation tenant et retour manuel
  dans chaque application, puis recueillir les preuves de recette.
- NO-GO si un contrôle nécessaire est absent, en échec ou non exécuté.
- Un GO Enterprise exige les résultats bruts, la revue du corpus indépendant,
  la preuve de protection production et l'approbation humaine explicite.

Ne jamais présenter un résultat simulé, un rapport partiel ou une simple
fusion de PR comme certification Enterprise.
