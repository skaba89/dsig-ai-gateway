# Vérifier le poste Windows et la découverte par Cursor

Le script teste le commit HEAD du dépôt indiqué, y compris si le dossier de travail contient des éditions
locales. Les éditions non commitées sont exclues de l'essai. Utiliser uniquement un commit et des hooks Git
de confiance. Fermer les opérations Git concurrentes. Aucune fusion, modification de politique PowerShell,
application Cursor ou requête de modèle n'est lancée.

## Cycle automatisé

Depuis la racine du dépôt sous Windows PowerShell 5.1, avec Git et Python 3.10 ou plus récent sur le PATH,
lancer le script depuis un terminal autorisé à exécuter des scripts locaux.

```powershell
$rapport = .\dev-accelerator-qualification\windows_cycle.ps1 -Repo (Get-Location).Path -Candidat corrige -PrepareCursor
$rapport
```

Sans `-PrepareCursor`, aucun dossier de démonstration n'est conservé. Le script crée des worktrees détachés
dans le dossier temporaire, avec un espace et un accent dans leur chemin. L'installeur et les tests de collision
s'y exécutent. Chaque worktree est retiré par Git sans suppression forcée. Si une vérification échoue et laisse
des changements, examiner les chemins indiqués avec `git worktree list` et `git -C CHEMIN status`. Les fichiers
temporaires sont à conserver pour le diagnostic jusqu'à identification de la cause. Ne pas supprimer un dossier
dont on n'a pas vérifié la provenance. Si la politique du poste refuse un script, noter le blocage.

Un résultat complet contient la révision, le système, le numéro de build, la version de PowerShell, les contrôles
réussis et `cursorFiles`. Le champ `cursorLoaded` reste nul. Un passage sur Windows Server ne valide pas Windows 11.

## Vérification dans l'éditeur

L'option `-PrepareCursor` crée un dossier temporaire distinct. Il contient les 20 fichiers SKILL.md, la règle
dsig.mdc et un document témoin. Il ne contient ni dépôt Git ni sources applicatives. Les instructions DSIG restent
internes. Utiliser un profil approuvé et ne transmettre aucun contenu à un service externe.

1. Relever le nom et la version de l'éditeur. Ouvrir uniquement le dossier `cursorFolder` affiché.
2. Examiner les règles du projet. Vérifier la présence de dsig.mdc, son périmètre `dev-accelerator/**` et son
   mode conditionnel. Ouvrir `dev-accelerator/probe.md`. Distinguer une règle listée d'une règle effectivement
   associée au document si l'interface le permet.
3. Examiner les skills de ce projet dans l'interface, sans envoyer de message. Vérifier la provenance locale
   des noms, dont dsig-ci et dsig-review. Une skill utilisateur du même nom ne constitue pas une preuve.
4. Si l'interface ne permet pas de confirmer un point, marquer ce point « non vérifié ». Conserver le rapport
   et les observations séparément. Fermer le dossier, puis le retirer après vérification de son contenu.

Conserver uniquement la révision, les versions, les statuts, le nombre de skills du projet et les écarts.
Retirer le chemin local avant partage. Les pages [règles](https://cursor.com/docs/context/rules) et
[skills](https://cursor.com/docs/context/skills) redirigent vers une documentation dont la compatibilité avec
la version installée doit être vérifiée sur le poste. Cette procédure ne mesure pas la qualité d'une réponse IA.
