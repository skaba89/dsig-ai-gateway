# Coordination Cursor / Codex

## Périmètre Codex

Codex reste propriétaire des opérations P11 à P24 sur le VPS : sauvegardes MinIO, restaurations PostgreSQL et des applications, configurations actives, timers systemd, supervision, notifications SMTP d'infrastructure, capacité réelle et maintenance de sécurité. Les chemins `/home/ubuntu/dsig-infrastructure360` et `/etc/dsig-rec` ne sont pas lus ni modifiés ici.

## Périmètre Cursor

Cursor prépare, dans ce dépôt et uniquement sous `cursor-industrialisation/`, les contrats et les contrôles des futurs déploiements. La branche de travail est `cursor/industrialisation-c01-c20-41b8`, issue de `main`. La branche `codex/d01-d12-candidat-20261211-v2` n'est pas utilisée.

## Chantiers autorisés

C01 à C20 décrits dans les documents de ce répertoire : architecture, contrats, admission, templates Compose, workflows réutilisables, release, dry-run, rollback planifié, sécurité de la chaîne, identité, notifications métier, documents, adaptateur Gateway, événements, design system, cockpit sur fixtures synthétiques, qualification sans score non mérité, tests locaux, plan d'intégration.

## Chantiers interdits

Connexion au VPS, modification des conteneurs, de Caddy, des bases, des timers, des sauvegardes MinIO, des workflows GitHub existants, publication GHCR, déploiement, redémarrage, changement DNS, exposition publique du cockpit.

## Fichiers dont Cursor est propriétaire

Tout le répertoire `cursor-industrialisation/`. Aucun fichier préexistant du dépôt n'est modifié par cette campagne.

## Dépendances entre les campagnes

L'admission peut comparer un budget déclaré à une mesure seulement si Codex fournit `provenance=codex-measured`, `measured_at` et `mem_available_mib`. Sans ces champs, le statut de capacité reste `unverified`. Aucune valeur de RAM du VPS n'est inventée.

## Points d'intégration futurs

`INTEGRATION_PLAN_CODEX.md` décrit les preuves attendues : capacité, sauvegarde, restauration, supervision. Elles alimenteront le cockpit sans second collecteur.

## Risques de conflit

Modifier un workflow, un script racine ou une branche Codex. Réutiliser un nom de volume, de port ou de réseau déjà pris sur le VPS au moment d'un vrai déploiement. Considérer une fixture synthétique comme une mesure.

## Procédure de résolution

Si un fichier hors de `cursor-industrialisation/` doit changer, Cursor s'arrête et ouvre une proposition séparée. Pas de force-push, pas de fusion automatique, pas de modification d'une branche Codex.

## Conditions de fusion

Revue humaine, `ruff check .` vert, tests de la passerelle inchangés, tests de ce répertoire verts, et accord explicite avant toute fusion dans `main`. L'intégration avec P11–P24 attend la consolidation Codex.
