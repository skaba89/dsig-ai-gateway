# Groupe C — contrôle hors ligne

Depuis la racine du candidat, exécuter `python3 scripts/v77_data.py` puis
`python3 -m unittest discover -s tests -p test_v77_data.py`. Le premier
programme émet un JSON agrégé et renvoie un code non nul si le panel diverge.
Aucun texte de réponse, identifiant utilisateur ou secret ne figure dans la sortie.

Sur la base eca39c2, les quatre tests unitaires locaux passent. Le CSV
synthétique de 80 lignes porte l’empreinte SHA256
`4666ef95e526ac0e8a20ea8348cee60e2cfec68d3685480f5b6e411b2dabb2f0`.
L’exercice local a mesuré 1 422 530 ns pour la relecture, les validations et la copie.

| Lot | État | Périmètre et suite |
|---|---|---|
| 07 | PARTIAL | Copie temporaire distincte, empreinte avant et après, troncature et écrasement refusés. RPO/RTO Contabo, sauvegarde chiffrée, PostgreSQL, Valkey et reprise après interruption restent à mesurer avec le parcours V18 isolé. |
| 09 | PARTIAL | Les cinq codes ont chacun 10 cas de calibration et 6 réservés. La revue native et les réponses réelles restent NOT_EXECUTED. Suivre [le protocole](languages/README.md). |
| 10 | PARTIAL | Dérive de composition du panel mesurée à 0. La suppression synthétique du soussou donne 0,2. Aucune conclusion sur la dérive des prédictions ou la pertinence métier. |

La distance de variation totale vaut la moitié de la somme des écarts absolus
entre fréquences observées et prévues des dix couples langue et partition.
Un doublement uniforme laisserait cette distance inchangée, d’où le contrôle
séparé de la taille et des doublons. Vérifier tout écart avant une nouvelle collecte.
Le registre signé de ml/dsig_ml/registry.py reste responsable de la provenance
des modèles. Le contrôle local ne charge aucun artefact et ne prend aucune décision SaaS.
