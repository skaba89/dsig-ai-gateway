# Windows, PowerShell 5.1

Aucun droit administrateur, aucune modification du PATH, du registre ou de la politique d'exécution. Installation de
Python et de Git : voir le [guide V4.8](../v48/WINDOWS-NON-ADMIN-GUIDE.md).

Depuis la racine du dépôt :

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File dev-accelerator\dsig.ps1 doctor
powershell.exe -NoProfile -ExecutionPolicy Bypass -File dev-accelerator\dsig.ps1 updates detect mcphub
powershell.exe -NoProfile -ExecutionPolicy Bypass -File dev-accelerator\dsig.ps1 qualify --sortie preuves-windows.json
```

`-ExecutionPolicy Bypass` vaut pour ce seul processus. Si une stratégie d'entreprise le refuse, lancer directement
`py -3 -B dev-accelerator\dsig.py doctor`, sans contourner la stratégie.

- `updates detect mcphub` indique si MCPHub Desktop est présent. **À lancer sur chaque poste** : la recherche n'a été faite que
  sur le serveur.
- La signature Authenticode est lue par PowerShell 5.1. Un résultat illisible donne `UNKNOWN`, jamais une acceptation.
- `gpg` et `cosign` sont facultatifs. Sans eux, le contrôle correspondant répond `UNKNOWN`.
