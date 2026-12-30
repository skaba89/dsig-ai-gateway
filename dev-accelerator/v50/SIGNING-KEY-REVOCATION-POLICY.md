# Clés de signature : confiance et révocation

Registre : [TRUSTED-SIGNING-KEYS.json](TRUSTED-SIGNING-KEYS.json), clés **publiques** seulement. Code :
`devsec/signing_keys.py`.

| Statut | Qui le pose | Effet |
|---|---|---|
| TRUSTED | une personne nommée, dans une PR relue | la signature peut être acceptée |
| UNKNOWN | par défaut : absente, mal documentée ou vérifiée il y a plus de 90 jours | nouvelle approbation bloquée, vérification humaine |
| EXPIRED | la date passée suffit | bloqué |
| SUSPENDED | outil ou personne | bloqué, réversible par une PR |
| COMPROMISED, REVOKED | outil ou personne, avec date et motif | bloqué définitivement |

Règles contrôlées par le code :

- Un refus connu l'emporte toujours, même si le registre est par ailleurs invalide ou périmé.
- `verify --base origin/main` refuse la suppression d'une entrée, la réactivation d'une clé retirée, y compris sous
  un autre nom, et la modification d'une empreinte.
- L'outil sait restreindre (`restrict`, aperçu par défaut), jamais approuver.
- Deux modifications concurrentes : une seule passe, l'autre reçoit « registre altéré » ou « en cours ».
- Une clé privée dans le registre le rend invalide.

Limites :

- **Pas de révocation universelle.** GPG et Authenticode publient des révocations ; minisign, donc les mises à jour
  Tauri, n'en a aucune. Pour ces formats, ce registre est la seule barrière.
- L'empreinte du registre ne protège que si elle est transmise par un autre canal. La vraie protection est la
  relecture de la PR et l'historique Git.
- Le contrôle du nom d'approbateur écarte les noms d'outils ; il ne prouve pas l'identité de la personne.
- Pour minisign, l'identifiant public ne fait que 64 bits : il suffit pour refuser, pas pour approuver.

Avis : `devsec/cves.py` interroge le CNA, OSV et NVD, garde un cache daté de 7 jours et signale les contradictions.
OSV et NVD recopient en général le CNA : leur accord n'est pas une confirmation indépendante.
