# Vérifier une mise à jour avant de l'approuver

`dsig.py updates verify FICHIER ...` répond à quatre questions séparées, chacune PASS, FAIL ou UNKNOWN.

| Contrôle | Question | Ce qu'il ne dit pas |
|---|---|---|
| intégrité | est-ce le contenu annoncé ? | rien sur l'auteur |
| authenticité | la signature vient-elle de cette clé ou de cette identité ? | si la clé est encore sûre |
| révocation | la clé est-elle signalée compromise ? | une fuite pas encore connue |
| confiance | une personne DSIG a-t-elle approuvé cette clé ? | si le logiciel est sain |

Les quatre doivent être PASS. Une signature valide ne prouve jamais l'absence de code malveillant.

## Formats

| Format | Outil | Preuve |
|---|---|---|
| SHA-256, liste SHA256SUMS | Python | tests |
| GPG | `gpg` déjà installé, trousseau jetable | vraies clés jetables : valable, expirée, révoquée, inconnue |
| Sigstore | `cosign` déjà installé, identité et émetteur exacts | version officielle `rust-v0.180.0` de Codex, le 30 décembre 2026 : acceptée intacte, refusée altérée ou avec une autre identité |
| Authenticode | Windows PowerShell 5.1 | `powershell.exe` réel, en CI Windows |
| minisign, attestations PyPI, signatures npm, images OCI, attestations GitHub | **non pris en charge** | réponse UNKNOWN, donc jamais approuvé |

Cosign peut contacter les serveurs publics de Sigstore ; seule l'identité du signataire y est concernée.

## Décision par version

`devsec/updates.py`, fonction `evaluate`. Les refus passent avant les informations manquantes.

- REVOKED : clé compromise ou révoquée.
- REJECTED : empreinte ou signature fausse, version interdite par un avis, retour arrière non autorisé.
- QUARANTINED : autre source que l'officielle, permission nouvelle.
- EXPIRED : clé ou approbation expirée.
- UNVERIFIED : il manque une preuve ou la décision humaine.
- DISCOVERED : fichier pas encore contrôlé.
- APPROVED : tout est réuni, pour **cette** version et **cette** empreinte seulement.

Un composant sans signature peut être approuvé par une personne ; le motif indique alors « authenticité non
démontrable ». Rien n'est jamais installé.

## Constats du 30 décembre 2026

- [Inventaire](SOFTWARE-UPDATE-INVENTORY.json) : 8 composants, **aucun approuvé**.
- Codex signe ses fichiers Linux avec Sigstore. Claude Code signe sa liste SHA256SUMS avec GPG ; sa clé publique n'a
  pas été comparée à une annonce officielle, elle n'est donc pas au registre.
- Dans ce dépôt, des actions GitHub et des images Docker sont désignées par une étiquette mobile et non par une
  empreinte. À traiter par le propriétaire de ces fichiers ; `dsig.py updates inventory` en donne la liste.
