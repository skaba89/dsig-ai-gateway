# Périmètre de sécurité

Les scripts hors ligne n'ouvrent aucune API. Aucune entrée utilisateur ne doit alimenter le registre FAQ. Seules les paraphrases publiques approuvées partageant un identifiant immuable sont admissibles après contrôle des droits et quotas. Construire Scope côté serveur avec empreinte des permissions, corpus, prompt et paramètres. Renouveler la génération à chaque révocation. Priorité au cache exact signé, expiration interne et Valkey, abstention sur panne, incohérence ou ambiguïté. Index limité à 128 candidats. Ne jamais intégrer les montants, données scolaires ou documents privés.

Le test fakeredis compare un échec exact sans extension à une réponse publique avec extension et vérifie révocation, altération, panne et changements de périmètre. Aucun cache activé dans le service.
CI contrôle Ruff, Bandit, dépendances, licences et images selon les workflows existants. Aucun nouveau modèle ou paquet applicatif. SBOM spécifique de livraison et absence de vulnérabilité critique ouverte restent à établir. Conserver les preuves privées sur l'hôte. Ne publier ni traces brutes, ni secrets, ni texte métier.
