# Supervision du candidat V7.7

Importer [le tableau](v77-grafana.json) dans un dossier Grafana privé réservé aux opérateurs de REC. Choisir la source Prometheus dédiée au candidat lors de l'import. Un seul hôte et une seule passerelle par source. Ne pas donner aux utilisateurs SaaS accès à cette source, qui contient des compteurs par tenant. Aucun jeton dans le tableau. Ne pas exposer Prometheus ni modifier le réseau de production.

La collecte V17 se fait toutes les 30 secondes. Attendre cinq minutes de trafic synthétique stable. Les quantiles sont estimés par histogrammes sur cinq minutes. Conserver les mesures individuelles du benchmark pour la décision de qualification. Une série absente reste inconnue.

| Signal | Vérification |
|---|---|
| Collecte à zéro | Suspendre la mesure. Examiner la cible Prometheus et la clé metrics:read sans la journaliser. |
| Premier contenu lent | Comparer attente, chargement, CPU et mémoire sur la même période. Ces quantiles ne s'additionnent pas. |
| Débit en baisse | Comparer vitesse individuelle des flux et débit global des sorties comptabilisées, y compris hors streaming. |
| Issues hors succès | Distinguer annulations, délais dépassés et indisponibilité avant toute nouvelle charge. |
| File figée | Contrôler la readiness authentifiée. Une panne Valkey peut laisser la dernière valeur publiée. |
| Disjoncteur ouvert | Suspendre les essais du modèle et vérifier sa disponibilité sur le candidat. |

La collecte HTTP ne prouve pas la disponibilité d'Ollama ou de Valkey. Le disque racine ne couvre pas forcément les volumes Docker. Les garde-fous du lanceur restent obligatoires. Aucun taux de succès du cache n'est extrapolé à partir des jetons. Import graphique et alerte Telegram en REC restent NOT_EXECUTED.
