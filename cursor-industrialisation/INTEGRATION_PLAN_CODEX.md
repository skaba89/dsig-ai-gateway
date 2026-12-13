# Plan d'intégration avec Codex

L'intégration finale n'est pas faite. Elle attend la consolidation P11–P24 et l'accord des propriétaires des fichiers.

## Données attendues de Codex

- Capacité mesurée : `provenance=codex-measured`, `measured_at`, `mem_available_mib`, et les autres budgets réels lorsqu'ils existent.
- Preuves de sauvegarde et de restauration, avec date et périmètre.
- Métriques de supervision déjà collectées. Cursor ne crée pas un second agent.
- Liste des ports, volumes et réseaux occupés sur le VPS au moment du rapprochement.

## Interfaces

- Admission : `validate_stack(manifests, capacity)`.
- Release : statut `approved` seulement après validation humaine, `deployed` hors de ce paquet.
- Cockpit : un instantané ne sera lisible que lorsqu'un contrat explicite remplacera le refus des sources live.
- Déploiement : `prepare` reste en dry-run tant que la cible n'est pas locale et qu'un nouveau mode n'a pas été autorisé.

## Fichiers à rapprocher

Les manifestes de `cursor-industrialisation/contracts/` avec les preuves que Codex déposera dans son périmètre. Ne pas copier ces preuves dans ce répertoire sans accord.

## Dépendances

Capacité réelle, fenêtres de maintenance, et propriété des scripts actuellement utilisés sur le VPS.

## Conflits potentiels

Même port, même volume, même réseau, ou un workflow GitHub modifié des deux côtés. La règle actuelle est : Cursor n'écrit que dans `cursor-industrialisation/`.

## Tests d'intégration futurs

Rejouer l'admission avec la capacité mesurée, refuser un budget supérieur, et vérifier qu'une fixture synthétique ne peut pas être présentée comme une mesure.

## Conditions de fusion et validations humaines

Revue de la PR, CI de la passerelle verte, accord pour fusionner dans `main`, puis accord séparé pour tout déploiement. Pas d'auto-merge.
