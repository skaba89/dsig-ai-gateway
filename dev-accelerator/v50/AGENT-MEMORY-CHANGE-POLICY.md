# Changer une mémoire ou une instruction d'assistant

Concerne `CLAUDE.md`, `AGENTS.md`, règles, skills, crochets et configurations MCP **du projet**. Les mémoires du
compte sont inventoriées sur demande, jamais modifiées.

```
python dev-accelerator/dsig.py agents memory preview CLAUDE.md --propose nouveau.md --assistant claude --raison "..." --write
python dev-accelerator/dsig.py agents memory approve ID --par "Prénom Nom"
python dev-accelerator/dsig.py agents memory apply ID --propose nouveau.md
python dev-accelerator/dsig.py agents memory rollback ID
python dev-accelerator/dsig.py agents memory verify
```

1. L'aperçu montre un diff masqué et un niveau de risque. Il ne modifie jamais le fichier.
2. Un constat bloquant interdit l'approbation : il faut corriger la proposition.
3. L'approbation et le retour arrière se confirment **au terminal**, par une personne nommée.
4. L'application exige le contenu exact approuvé et un fichier inchangé depuis l'aperçu.
5. Une interruption se reprend : relancer la même commande. Après un arrêt brutal, supprimer d'abord
   `.git/dsig-memoire/verrou`, une fois certain qu'aucune autre opération n'est en cours.
6. Une version qui contenait un secret n'est ni sauvegardée ni restaurée.

États : PROPOSED, REVIEW_REQUIRED, APPROVED, REJECTED, APPLIED, ROLLED_BACK. Ils sont gardés dans le dossier Git
commun (`dsig-memoire`), hors des fichiers suivis. Ce dossier contient l'ancienne version des fichiers, sans secret
reconnu.
