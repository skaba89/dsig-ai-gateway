# Continuité PostgreSQL et pgvector

Le workflow integration et la qualification stricte V7.7 exécutent le même exercice sur une instance candidate dédiée. Le script ajoute deux vecteurs synthétiques tridimensionnels et un index HNSW, puis produit une archive chiffrée temporaire. Après la sauvegarde, une troisième écriture matérialise la perte attendue en cas de panne. La source reste intacte après cette écriture. La restauration se fait sur une seconde instance sans réseau, sans accès aux volumes de production.

La réussite exige les deux lignes et leurs valeurs exactes, l'absence de la troisième, un index HNSW valide et prêt et le bon voisin par distance cosinus. Le test ne mesure pas les performances de recherche.

* `synthetic_recovery_ms` mesure le délai de la panne simulée jusqu'à la validation SQL, démarrage du conteneur compris.
* `recovery_point_age_upper_ms` majore l'âge du point de reprise en partant d'avant la création des données de test. Une écriture témoin postérieure à la sauvegarde est perdue.
* Ces mesures sur horloge monotone ne prouvent aucun engagement RPO ou RTO de production. Le redémarrage applicatif, les ACL, les secrets et la restauration des modèles restent hors périmètre.

Les tests Python simulent uniquement les sorties du client SQL. Conserver la preuve du workflow et les résultats privés de Contabo séparément.
