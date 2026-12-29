# Windows 11 sans droits administrateur (P15)

Tout s'exécute avec le compte courant. Rien ne modifie le PATH système, la politique d'exécution ou le registre.

## Vérifier

```powershell
$PSVersionTable.PSVersion
Get-Command git, python, py, uv -ErrorAction SilentlyContinue | Select-Object Name, Source
Set-Location dev-accelerator
py -3 -B -m devsec.pycompat doctor --root ..
```

Si `python` ouvre le Microsoft Store, l'alias est signalé « interpreteur-muet ». Utiliser `py -3`.
Si la politique refuse un script `.ps1`, lancer directement la commande `py -3 -B` correspondante sans changer la politique.

## Installer un serveur MCP, après accord

1. Le serveur doit être APPROVED dans `MCP-SECURITY-REGISTER.json`. Aucun ne l'est à ce jour.
2. Afficher le plan. Il ne crée aucun fichier.

```powershell
py -3.12 -B -m devsec.pycompat install mcp-server-git VERSION VERROU.txt
```

3. Relire le verrou : chaque ligne porte une version exacte et une empreinte sha256.
4. Relancer avec `--appliquer --autorisation REFERENCE --empreinte VALEUR_AFFICHEE`.

L'environnement est créé sous `%LOCALAPPDATA%\dsig\mcp\PAQUET-VERSION`. Un dossier existant est conservé et
l'opération s'arrête. L'outil refuse une console élevée. Pour revenir en arrière, retirer la configuration du serveur,
puis supprimer ce seul dossier.

## Statut

L'installation simulée est testée par une vraie création d'environnement et une roue locale factice, y compris sous
Windows Server en CI. Windows 11 sur le poste DSIG : NOT_TESTED.
