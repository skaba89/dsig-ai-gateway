# P06 — campagne locale des modèles exacts

Pas de téléchargement, pas d'inférence payante, pas d'accès à la passerelle ni de
qualification automatique. Les 18 combinaisons de six langues et trois tâches
sont rendues visibles, même en l'absence de candidat exact.

```
cd ml
python -m language_ai.benchmark_campaign --weights /chemin/local/poids
```

Sortie 3 : inventaire uniquement, aucun modèle mesuré. Les fichiers sont recherchés
dans les sous-dossiers portant l'identifiant du modèle uniquement après le contrôle
de licence (Registry Stage.RUN), puis contrôlés selon les empreintes épinglées.
`READY_FOR_ADAPTER` signifie seulement que les prérequis fichier et licence passent.
Ce n'est ni une mesure, ni une validation linguistique.

`run_translation` constitue un point d'intégration interne pour les adaptateurs P03 ;
il refuse tout autre identifiant/révision, tout moteur fixture, et tout journal
préexistant. Le moteur de confiance doit imposer le délai et le confinement hors
ligne, et attester sa propre identité. La mémoire disque sont contrôlés avant
appel. Aucun adaptateur réel n'est sélectionné dans cette CLI ; P04/P05 devront
être qualifiés séparément pour TTS/ASR. Les mesures automatiques ne remplacent
jamais une référence linguistique indépendante. Pas de passage en production.

Les tests sont exclusivement des essais de contrôle sur données artificielles,
pas une mesure d'un modèle. Aucun poids commercialement autorisé dans le registre
à la date du cadrage ; la situation doit être réévaluée avec la preuve juridique.
