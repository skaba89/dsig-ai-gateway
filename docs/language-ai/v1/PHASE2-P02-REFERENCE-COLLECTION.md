# Phase 2 / P02 — Collecte de références et lexique routier

Réutilise les 60 phrases françaises L05a existantes : **60 × 6 = 360 emplacements à compléter**,
aucune traduction de référence ni voix inventée. Ajoute 24 concepts routiers, soit 144 emplacements
lexicaux. Les contrastes gauche/droite, obligation/permission, interdit/permis, unités et négations
sont prioritaires. Le lexique est pédagogique, pas une liste officielle des règles guinéennes.

```sh
cd ml
python -m language_ai.reference_collection slots --out /chemin/prive/cases.jsonl
python -m language_ai.reference_collection glossary --out /chemin/prive/glossary.jsonl
```

Créer le répertoire privé avant exécution, utiliser un chemin adapté sous Windows. Les fichiers ne sont
jamais écrasés. Aucun réseau, dépendance, modèle, traduction automatique ni données personnelles.
Les six variantes exactes du registre sont conservées ; une variante voisine ne doit pas être substituée.

## Revue indépendante

Appliquer le [kit de référence existant](../../languages/README.md). Séparer l'auteur de la traduction
et le vérificateur bilingue, consigner preuves de provenance/droits et variante régionale. Pour les
termes critiques, prévoir termes locaux attendus/interdits puis revue des paraphrases équivalentes.
La collecte ne nécessite pas que l'évaluateur enregistre une voix. Aucun modèle ne peut être son propre
référent. Les cas publics ne remplacent pas un held-out privé indépendant.

Après vérification humaine, conserver uniquement les lignes revues dans un fichier privé,
avec statut HUMAN_REVIEWED, traduction, identifiants pseudonymisés auteur/relecteur distincts,
evidence, rights_evidence, variant, listes required/forbidden. L'empreinte du texte source exige
la stabilité du scénario. Préserver les accents et caractères spéciaux.

```sh
python -m language_ai.reference_collection reviewed-candidate --reviews /chemin/prive/reviews.jsonl --out /chemin/prive/bench-candidate.jsonl
```

Cette commande ne valide que la structure, refuse doublons, variantes non exactes, copie française,
contradictions ou preuves manquantes. Sa sortie est un candidat au format L05a, non une qualification :
le champ approved_by est un identifiant fourni et non une authentification. Vérifier au préalable les
preuves réelles et conserver le journal des droits et des revues en privé avec les empreintes.
Ne jamais intégrer la sortie privée ni les données de revue dans Git sans autorisation spécifique.
Le registre L01 reste incontournable pour chaque modèle et la qualification finale reste humaine.

**Verdict à la livraison : 360 emplacements vides, 144 termes à compléter, zéro référence validée,
zéro langue qualifiée.** Tests locaux structurels, aucun benchmark d'un modèle.
