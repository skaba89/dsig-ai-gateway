# Identité des serveurs MCP

| Classe | Condition |
|---|---|
| OFFICIAL_VERIFIED | classé officiel dans le registre MCP, et attestation publiée depuis le dépôt déclaré |
| COMMUNITY_VERIFIED | même preuve, et serveur approuvé par une personne |
| INTERNAL_DSIG | classé interne dans le registre MCP |
| UNVERIFIED | aucune attestation. Ne veut pas dire malveillant |
| SUSPICIOUS | contradiction : autre dépôt, empreinte différente, provenance modifiée, marque revendiquée sans preuve |
| BLOCKED | quarantaine, rejet ou révocation |

**Une classe n'est jamais une autorisation d'usage.** L'approbation reste une décision humaine dans le registre MCP V4.8.

- Un nom proche d'un serveur connu est signalé, sans changer la classe : ce n'est pas une preuve.
- Les liens d'une page PyPI ou npm sont écrits par celui qui publie : ils peuvent contredire, jamais prouver.
- Une attestation ne vaut que pour la version lue, sur GitHub, et si tous les fichiers viennent du dépôt déclaré.
- Une attestation prouve l'origine d'un paquet, pas la sûreté de son code.

Une configuration est refusée si le serveur est absent du registre, sans version exacte, distant, sans paquet
identifiable, servi par un index non standard, lancé dans une autre version que celle relue, accompagné d'un paquet ajouté
ou d'une variable qui change le code lancé, ou s'il ouvre tout le compte ou le disque.

```sh
python3 -B dev-accelerator/dsig.py mcp identity verify
python3 -B dev-accelerator/dsig.py mcp identity refresh   # lit PyPI et npm, noms publics seulement
```

**Limite.** L'attestation est celle que servent PyPI et npm, qui la vérifient à la publication. Sa signature n'est pas
revérifiée ici ; `updates verify` le fait avec `cosign` pour un fichier local.
