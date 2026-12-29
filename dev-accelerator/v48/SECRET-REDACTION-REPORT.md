# Masquage des secrets (P09 à P12)

Module `devsec/redact.py`, bibliothèque standard seule. Le masquage a lieu avant l'émission, le stockage ou l'envoi.

| Besoin | Fonction |
|---|---|
| Texte libre, stdout, stderr | `redact(texte, known=())` |
| Sorties et erreurs de Git, réponses MCP | `redact_git` : retire l'utilisateur HTTP, la requête et le fragment de toute URL |
| JSON, attributs OpenTelemetry, variables Docker | `redact_obj` |
| Exceptions imbriquées | `redact_exception` : types et messages, sans pile |
| Journaux Python | `RedactingFormatter` |
| Flux par fragments | `StreamRedactor`, ou `commande 2>&1 \| python -m devsec.redact` depuis `dev-accelerator` |
| Preuves et artefacts | `devsec/evidence.py export` puis `verify` |

Les marqueurs ont la forme `[REDACTED:type]`. `known` retire une valeur connue sous ses formes brute, JSON, pourcent,
hexadécimale et base64 (trois alignements).

## Échec fermé

L'export des preuves se fait en tout ou rien. Il est bloqué, avec un message générique, si un fichier est illisible,
binaire, trop gros, lié, mal nommé, ou si une seconde passe modifie encore le résultat. Un flux sans frontière sûre
au-delà de 1 Mo est abandonné.

## Ce qui est mesuré

Le corpus de `test_devsec_redact.py` est entièrement synthétique et construit à l'exécution : 51 formes de secrets,
chacune passée par les deux moteurs, et 36 textes utiles au diagnostic qui doivent rester identiques. Le flux est
découpé par 1, 7, 64 et 5 000 caractères. Environ 0,5 Mo de journal par seconde sur le poste de développement.

## Limites

- Un secret sans nom, sans forme connue et non fourni dans `known` n'est pas reconnaissable.
- Un mot de passe annoncé par une phrase libre (« le mot de passe est … ») n'est pas détecté.
- Hors guillemets, une URL Git s'arrête au premier blanc. Un jeton contenant un blanc non encodé dépasserait.
- Le choix en cas de doute est de masquer : une valeur anodine après `secret:` disparaît aussi.
- Le masquage n'est pas une révocation. Un secret déjà affiché ailleurs doit être remplacé par son propriétaire.
