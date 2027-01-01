# ADR 001 : contrat des langues dans la passerelle

Date : 01/01/2027. Statut : proposé. Aucun code ni contrat modifié par ce document.

## Contexte

- Les travaux `stt` et `tts` existent déjà dans `/v1/jobs` et sont refusés (`400 job_type_disabled`).
- `/v1/jobs` apporte déjà l'authentification par tenant, les quotas, l'idempotence, l'annulation et la reprise.
- `SttRequest.language` et `TtsRequest.voice` n'acceptent ni `sus-Latn` ni une variante exacte.
- Aucun modèle de voix utilisable commercialement n'a été trouvé, et aucun modèle n'est encore autorisé (PR #290).
- CodeRoute consomme des fichiers préparés à l'avance. Il n'appelle aucune IA pendant une séance.

## Décision

1. **Produire par lots, hors passerelle, d'abord.** L'outil en ligne de commande suffit au premier pilote.
2. **Ne pas créer** `/v1/language/translate`, `/tts`, `/asr` ni `/jobs`. Ils doubleraient `/v1/jobs`.
3. Quand un premier modèle sera autorisé **et** mesuré, une PR dédiée à `contracts/` ajoutera :
   - le type de travail `translate`, et un champ facultatif `locale` (`sus-Latn`) pour `stt` et `tts` ;
   - `GET /v1/language/capabilities`, qui liste par variante et tâche ce qui est réellement disponible ;
   - les scopes `language:translate`, `language:tts`, `language:asr`, exigés en plus de `jobs:write`.
4. Exécution dans un conteneur séparé, réseau privé, un seul travail à la fois, profil désactivé par défaut.
5. Aucune clé de passerelle dans un navigateur. Aucun repli vers un service payant, une langue voisine ou le français.

## Erreurs prévues

`unsupported_locale`, `locale_not_exact`, `license_blocked`, `review_required`, `timeout`, et les codes
existants `quota_exceeded`, `model_unavailable`, `busy`.

## Conséquences

- Aucun contrat publié pour une capacité qui n'existe pas encore ; `docs/openapi.json` et les SDK ne changent pas.
- Le SDK Python existant couvre déjà les travaux. Les types TypeScript seront régénérés avec le contrat.
- Coût : un client qui veut découvrir les langues devra attendre l'étape 3.

## Alternative écartée

Ouvrir tout de suite cinq routes `/v1/language/*` fermées. Elles figeraient un contrat avant toute mesure,
et un renommage imposerait ensuite une version `/v2`.
