# Windows PowerShell 5.1

Sans droit administrateur, sans module à installer. Depuis la racine du dépôt :

```powershell
# Sans Python : paquets installés comparés à la quarantaine
powershell.exe -NoProfile -ExecutionPolicy Bypass -File dev-accelerator\python-env.ps1 -Utilisateur

# Avec Python 3.10 ou plus récent
powershell.exe -NoProfile -File dev-accelerator\dsig.ps1 python inventory --utilisateur --resume
powershell.exe -NoProfile -File dev-accelerator\dsig.ps1 dependencies exposure
powershell.exe -NoProfile -File dev-accelerator\dsig.ps1 incidents assess --utilisateur
```

`Bypass` ne vaut que pour ce lancement. Si une stratégie de l'entreprise l'interdit, ne pas la contourner : demander à
l'administrateur.

| Code de `python-env.ps1` | Sens |
|---|---|
| 0 | rien trouvé dans les dossiers lus |
| 1 | paquet refusé ou trace de la campagne : ne rien lancer, suivre [la procédure](SUPPLY-CHAIN-INCIDENT-PLAYBOOK.md) |
| 2 | lecture incomplète : ne pas conclure |

Le script lit des métadonnées. Il ne lance pas Python, n'ouvre ni `.env` ni jeton et n'écrit rien. Il est essayé en CI sous
Windows Server 2025 avec PowerShell 5.1. **Aucun poste Windows 11 réel n'a été essayé.**
