# Clé de signature compromise : marche à suivre

1. **Suspendre** : `python dev-accelerator/dsig.py keys restrict CLE --statut SUSPENDED --motif "..." --write`, puis PR.
   Si l'avis est confirmé, utiliser COMPROMISED avec `--avis CVE-...`.
2. **Identifier** les versions touchées : `dsig.py advisories refresh CVE-...`, puis l'avis de l'éditeur.
3. **Chercher** les installations sur chaque poste : `dsig.py updates detect NOM`. Une absence de résultat ne couvre
   pas les versions portables.
4. **Couper les mises à jour automatiques** du logiciel et ne plus rien installer signé par cette clé. Une signature
   valide ne prouve plus rien.
5. **Préserver** les preuves : versions, dates, empreintes. Passer par `dsig.py evidence export`.
6. **Si une mise à jour a été installée après la fuite** de la clé : traiter le poste comme suspect. Depuis un
   **autre** poste sain, renouveler les identifiants qui y étaient accessibles.
7. **Attendre une nouvelle clé** annoncée par un canal que l'ancienne clé ne contrôle pas : site officiel, avis de
   sécurité, compte vérifié. Une rotation signée seulement par la clé compromise ne vaut rien.
8. **Créer une nouvelle entrée** avec `remplace`. Ne jamais modifier l'ancienne.
9. **Qualifier** la version corrigée comme une nouvelle version.
10. **Décision humaine** avant toute réinstallation.

Rien n'est désinstallé, révoqué ni remplacé automatiquement.
