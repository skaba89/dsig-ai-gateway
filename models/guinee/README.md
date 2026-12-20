# DSIG Guinée v0

Prototype local pour comparer des traductions à des réponses humaines. Aucune
langue qualifiée et aucun poids entraîné ici. La base reste Qwen3 1.7B. Le
[Modelfile](Modelfile) fixe des consignes et les limites de génération.
Les exemples facultatifs restent dans le contexte et sont lisibles dans le
modèle. Ne jamais inclure de secret, de donnée personnelle ou de texte client.

| Code | Variété cible en alphabet latin | Clé de revue |
|---|---|---|
| sus | soussou de Guinée | soussou |
| emk | maninka de Kankan | malinké |
| fuf | pular du Fouta-Djalon | pular |

Chaque essai implique le français (fr). Conserver les directions séparées.
L’écriture n’ko, l’adlam, la parole et les autres variétés ne sont pas évalués.

## Construire uniquement en environnement candidat

Utiliser un Ollama temporaire sans réseau externe, sans port publié, sans
volume de production, avec une copie vérifiée de qwen3:1.7b dans un magasin
privé inscriptible. Les commandes ci-dessous sont destinées à l’intérieur de
cet environnement isolé. Ne jamais les lancer dans le service Ollama partagé.
Vérifier au préalable le digest complet de la base, la version du moteur et
l’absence d’un candidat portant déjà ce nom. Si la base manque, arrêter.

```bash
set -eu
export OLLAMA_HOST=127.0.0.1:11434
ollama show qwen3:1.7b >/dev/null
if ollama show dsig-guinee:v0 >/dev/null 2>&1; then exit 1; fi
ollama create dsig-guinee:v0 -f models/guinee/Modelfile
ollama run dsig-guinee:v0 '{"source":"fr","cible":"sus","texte":"Le reçu ABC-17 indique 25000 GNF."}'
```

Conserver le digest du candidat et le SHA du dépôt dans le dossier de preuve.
Ne pas inscrire ce profil dans le routage de production. Une sortie fluide ou
une réponse contenant les bons chiffres ne démontre pas la fidélité.

## Ajouter des exemples validés

Préparer hors dépôt un tableau JSON de trois à six paires courtes. Chaque
objet fournit language, fr, translation, split égal à train, rights_cleared
égal à true et approved_by contenant deux identifiants pseudonymes distincts.
Le responsable du corpus vérifie les droits, la distinction des personnes,
la variante régionale, la fidélité et l’absence de recoupement avec les cas
réservés. Le compilateur vérifie la structure de ces déclarations et quelques
repères numériques. Il ne valide ni les traductions ni les droits lui-même.

```bash
python3 scripts/qualification/guinee_model.py pairs.json candidate.Modelfile
```

Utiliser le fichier produit à la place du profil initial dans un nouveau
candidat isolé. Comparer les résultats à la base sans exemples, à prompts
identiques. Documenter les refus, erreurs techniques, pertes de nombres,
changements de négation et divergences entre deux évaluateurs indépendants.
Ne jamais utiliser les textes de test comme exemples. Aucune promotion
automatique sur la base de cette évaluation exploratoire.

Références — [format Ollama](https://docs.ollama.com/modelfile),
[maninka oriental](https://glottolog.org/resource/languoid/id/east2426),
[pular](https://glottolog.org/resource/languoid/id/pula1262).
