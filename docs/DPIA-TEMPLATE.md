# Analyse d'impact relative à la protection des données (AIPD) — modèle

> À remplir **par application** (une AIPD pour GuineaCare, une pour Gestion
> Scolaire Pro, etc.) avec le responsable de traitement, puis validée par le
> juriste/DPO. Ce modèle n'a aucune valeur juridique tant qu'il n'est pas rempli
> et signé.

## 1. Description

- Application et client responsable de traitement :
- Finalités précises de l'usage de l'IA (ex. résumé de dossier, extraction de factures) :
- Catégories de personnes concernées (patients, élèves mineurs, clients…) :
- Catégories de données (dont données sensibles : santé, mineurs, financières) :
- Flux : application → Gateway (127.0.0.1 / réseau privé) → Ollama local. Aucun tiers.
- Volumes estimés et fréquence :

## 2. Nécessité et proportionnalité

- Minimisation : quelles données sont réellement nécessaires dans le prompt ou le document ? Pseudonymisation possible avant envoi ?
- Durées de conservation retenues (voir RETENTION.md) :
- Information des personnes et exercice des droits (accès, effacement : `scripts/31-retention.sh erase`) :

## 3. Risques

| Risque | Source | Vraisemblance | Gravité | Mesures existantes | Mesures à ajouter |
|---|---|---|---|---|---|
| Accès d'un tenant aux données d'un autre | défaut applicatif | | | RLS forcée testée | |
| Fuite par les journaux | journalisation | | | aucun contenu journalisé (testé) | |
| Réponse erronée du modèle utilisée comme décision | qualité du modèle | | | modèle 0.6B : qualité insuffisante mesurée | validation humaine obligatoire |
| Injection d'instructions dans un document | document malveillant | | | sources traitées comme données | |
| Perte / vol de sauvegarde | exploitation | | | archive locale | chiffrement V18 |
| Indisponibilité | VPS partagé | | | garde-fou mémoire, mode dégradé SaaS | |

## 4. Décision

- Risque résiduel acceptable ? ☐ oui ☐ non — conditions :
- Données réelles autorisées à partir du : 
- Signatures (responsable de traitement, DSIG, DPO) :
