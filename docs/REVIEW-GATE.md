# Relecture indépendante et qualification

L’auteur publie le SHA complet, le périmètre à relire et les preuves de test.
Un relecteur avec un compte GitHub distinct vérifie ce SHA, documente les
observations bloquantes dans la PR et demande les corrections en utilisant
la relecture GitHub. L’auteur relie chaque correction à un commit et à un test,
puis indique le nouveau SHA. Le relecteur rouvre le diff, vérifie les corrections,
résout les discussions et approuve la nouvelle tête. Une approbation d’un
commit précédent apparaît dans l’historique.

Exécuter le script avec une session `gh` ayant accès en lecture au dépôt et aux
artefacts Actions. Conserver les sorties JSON avec la PR et le dossier de qualification.
Ajouter les contrôles par périmètre au moment de la demande de relecture.
Pour du RAG, inclure notamment `rag-eval / measure`. Pour une modification de
la restauration, inclure `backup-restore / backup-restore`.

```bash
python scripts/review_gate.py pre 123 "$HEAD_SHA" --repo OWNER/REPO \
  --require-check 'rag-eval / measure' > reports/review-123.json
gh pr merge 123 --repo OWNER/REPO --merge --match-head-commit "$HEAD_SHA"
python scripts/review_gate.py post 123 "$MERGE_SHA" --repo OWNER/REPO \
  > reports/qualification-123.json
```

Le mode `pre` exige une approbation Github du SHA complet par un compte
collaborateur distinct, des discussions résolues, les contrôles CI attendus
et un rapport JUnit d’intégration de la PR avec zéro test ignoré ou en échec.
La qualification après fusion exige les workflows `ci`, `integration` et
`backup-restore` du commit fusionné sur la branche cible. Cette étape est prévue
pour les branches `integration/**` et `main`, où tournent les workflows push.
Les vérifications spécifiques d’un lot et les résultats métier restent dans
le dossier de qualification.

| Événement | Pièce à conserver |
|---|---|
| Candidat | PR, branche cible, auteur, SHA complet et contrôles par périmètre |
| Observation bloquante | URL de la discussion, scénario, résultat attendu |
| Correction | SHA, test de régression ou preuve et discussion résolue |
| Nouvelle relecture | Compte distinct, SHA et URL de l’approbation |
| Validation | Résultats avant fusion et qualification après fusion |

Une relecture conduite dans une autre session sous le même compte peut être
documentée dans l’historique. La preuve vérifiée automatiquement utilise une
approbation formelle par une identité GitHub distincte. La fusion reste soumise
aux protections GitHub. [Relectures GitHub](https://docs.github.com/en/rest/pulls/reviews)
et [fusion liée au SHA](https://cli.github.com/manual/gh_pr_merge).
