# Code exécuté à l'import

| Besoin | Commande |
|---|---|
| Modules importés, masquages, fichiers de démarrage | `python imports surface` |
| Effets visibles dans un dossier de paquet | `python imports audit --root DOSSIER` |

**Lecture statique.** Elle suit les fonctions appelées pendant l'import, y compris dans les modules frères, les fils
d'exécution et `cmdclass`. Sont bloquants : commande lancée, réseau, suppression, registre Windows, fichiers sensibles,
persistance, presse-papiers.

**Essai isolé.** `import_guard.trial` importe un contenu déjà relu, identifié par son empreinte, dans un processus
jetable : sans variable héritée, avec délai et crochet d'audit. Tout autre contenu est refusé avant exécution. Aucune
commande ne l'expose : l'essai se lance depuis un test, après relecture.

**Contrôles du projet.** Un fichier local qui prend le nom d'un module standard ou déclaré, un `sitecustomize.py`, un
`usercustomize.py` ou un `.pth` contenant du code sont refusés.

**Limites.**

- Un code masqué ou construit à l'exécution échappe à la lecture. Le crochet d'audit observe et refuse, mais ce n'est pas
  une clôture : un code natif, ou un code Python assez rusé, le contourne.
- Mesure sur 38 paquets courants installés : 5 ou 6 sont signalés à tort comme bloquants, dont click et httpx. Une
  personne doit relire le constat. `packages inspect` refuserait aussi ces paquets :
  son REFUSE demande alors une décision humaine, il ne prouve pas une malveillance.
