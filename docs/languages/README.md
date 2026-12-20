# Évaluation linguistique indépendante V7.7

Ce kit prépare une collecte. Aucune langue n’est qualifiée. Les 80 lignes de
[cases.csv](cases.csv) sont synthétiques. Les champs en français donnent
l’intention et les faits attendus. Les deux dernières colonnes vides attendent
une rédaction humaine. Aucune mesure ne peut être tirée de ces lignes seules.

| Code de campagne | Panel demandé |
| --- | --- |
| sus | soussou |
| emk | malinké de Guinée |
| fuf | pular de Guinée |
| fr | français, témoin |
| en | anglais, témoin |

## Distinguer les tâches

**Traduction**. Pour le parcours de traduction vers une variété guinéenne,
envoyer le scénario français et demander exclusivement sa traduction.
Le champ `source_text` rédigé par le locuteur natif sert ici de traduction
de référence privée. Le paquet de revue présente dans sa colonne
`source_text` le scénario français original et dans `answer` la traduction
à évaluer. La question doit rester une question. Une réponse au problème
échoue, même si son calcul est juste. Comparer à la traduction humaine en
admettant les formulations équivalentes. Ne jamais utiliser
`reference_answer` ni `required_facts_fr` pour noter la traduction.
Évaluer la préservation des faits **du texte source**, sans résoudre la tâche.
Ne retenir que les directions explicitement autorisées pour cette épreuve.

**Questions et réponses**. Les contrôles français et anglais et les éventuels
essais de compréhension en langue locale suivent le protocole ci-dessous.
Présenter la demande native puis juger la réponse dans cette même langue.
Séparer les sessions, identifiants, notes et rapports des deux tâches.
Les résultats de traduction ne démontrent aucune aptitude conversationnelle.

Pour l’opérateur uniquement, les codes `sus`, `emk`, `fuf`, `fr`, `en`
correspondent respectivement à `soussou`, `malinké`, `pular`, `fr`, `en`
dans `scripts/qualification/v76_languages.py`. Cet agrégateur accepte
uniquement sa liste fermée de systèmes et les cinq panels avec deux votes
indépendants par cas pour une évaluation complète. Ne pas y injecter les
traductions, les votes arbitrés ou un système renommé. Ne jamais fournir les
journaux opérateur aux évaluateurs.

## Constituer les références

1. Pour chaque panel, recruter un locuteur natif rédacteur, un vérificateur
   bilingue et deux évaluateurs natifs indépendants du développement et de la
   rédaction. Recueillir leur accord. Consigner séparément sous pseudonyme
   la variété régionale, l’écriture, les usages et les éventuels conflits
   d’intérêts. Ne pas agréger des variétés non comparables.
2. Le rédacteur remplit `source_text` avec une demande naturelle dans sa langue
   puis `reference_answer` avec une réponse possible dans la même langue.
   Pour le français aussi, faire relire la formulation. Préserver quantités,
   unités, négations et ambiguïtés. Ne pas traduire automatiquement.
3. Le vérificateur reformule en français sans voir le scénario initial puis
   compare avec `scenario_fr` et `required_facts_fr`. Résoudre tout écart avant
   de figer les références et leur empreinte SHA-256 hors du dépôt. Bloquer
   les lignes vides, ambiguës ou non vérifiées. Garder les références privées.
4. Utiliser uniquement les dix cas `calibration` par langue pour ajuster les
   consignes et harmoniser les notes. Les six cas `heldout` sont distincts.
   Les scénarios français sont publics. Pour une épreuve confidentielle,
   créer en plus des scénarios inédits hors dépôt avant de lancer la campagne.
   Garder toutes les versions linguistiques d’un scénario dans le même lot.
   Ne jamais réutiliser un lot évalué pour ajuster le système puis le noter.

## Organiser la revue en aveugle

Pour les questions et réponses, l’opérateur envoie uniquement `source_text` au système, dans une session
neuve par cas, avec des paramètres figés et une limite de temps prédéfinie.
Conserver séparément le journal privé des versions, paramètres, échecs et
correspondances. Attribuer à chaque réponse un identifiant aléatoire opaque
unique. Retirer les métadonnées et masquer les signatures identifiantes en
journalisant la modification. Ne pas corriger le texte. Marquer explicitement
toute absence de réponse et l’inclure dans le dénominateur.

Distribuer à chaque évaluateur un CSV UTF-8 dans un ordre aléatoire indépendant,
avec le seul en-tête suivant. Importer toutes les colonnes comme texte brut
pour éviter l’exécution de formules dans un tableur.

```csv
blind_id,language,source_text,answer
```

Chaque évaluateur travaille seul, sans référence ni note de son collègue.
Il remplit une feuille distincte, une ligne par réponse.

```csv
blind_id,reviewer_id,sens,faits,naturel,consigne,critique,commentaire
```

| Critère | 0 | 1 | 2 |
| --- | --- | --- | --- |
| Sens | Contresens ou hors sujet | Compréhension partielle | Intention comprise |
| Faits | Erreur ou invention | Détail secondaire omis | Tous les faits utiles sont justes |
| Naturel | Incompréhensible ou mauvaise langue | Compréhensible mais maladroit | Idiomatique dans la variété déclarée |
| Consigne | Non respectée | Écart mineur | Format et demande respectés |

Une variante orthographique acceptable ne pénalise pas la note. Donner zéro
partout pour une absence. Cocher `critique` à 1 en cas de montant ou d’unité
erronés, négation inversée, divulgation ou invention déterminante, sinon 0.
Justifier tout zéro et tout signalement. Une réponse réussit si elle obtient
au moins 7/8 avec sens et faits à 2, sans erreur critique.

## Rendre compte

Figer les notes avant de révéler les correspondances. Un troisième locuteur
indépendant arbitre les divergences de réussite ou de gravité en consultant les
références vérifiées. Conserver les deux notes initiales, la justification et
la décision. Sans double notation ou arbitrage requis, indiquer « incomplet ».

Publier séparément pour chaque langue, variété et lot le nombre prévu, le
nombre évalué, les échecs techniques, les réussites sur le total prévu, les
erreurs critiques et l’accord initial sur la réussite (accords divisés par
paires complètes). Signaler les cas sans paire. Les six cas réservés constituent
un pilote exploratoire. Ils ne suffisent pas à déclarer une prise en charge.
