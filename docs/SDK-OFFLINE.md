# Travaux différés côté serveur

Le module TypeScript `@dsig/ai-gateway/dist/src/offline.js` fournit
`OfflineJobs` sous Node.js 20. Une application choisit explicitement les types
de travaux qu’elle accepte en différé. Réserver un répertoire privé par
couple tenant/application et confier les écritures à un seul runtime Node.
Les instances de la file qui partagent le même répertoire dans ce runtime
utilisent une séquence d’écriture commune. Fournir une clé AES de 32 octets
depuis le coffre du service.
Les permissions de ce dossier et ses sauvegardes suivent celles du backend.

```ts
const outbox = new OfflineJobs({
  directory: applicationStateDirectory,
  scope: "dsig-rec/expense-app",
  key: encryptionKeyFromVault,
  allowedTypes: new Set(["ml_classify"]),
});

await outbox.enqueue({
  id: stableOperationId,
  type: "ml_classify",
  reference: immutableBusinessRecordVersion,
  validForMs: 6 * 60 * 60 * 1000,
});

const receipt = await outbox.replayNext(gateway, loadStoredJobPayload);
```

Le serveur continue à prendre des demandes locales pendant la coupure.
Une boucle de synchronisation appelle `replayNext` pour une entrée à la fois
après rétablissement du réseau, et applique ses délais réseau avec le SDK.
Une lecture locale momentanément en échec ou une erreur transitoire Gateway
laisse l’entrée à traiter. Le temps restant est transmis à `submitJob` pour
borner les retries HTTP du SDK. Le chargeur renvoie `null` lorsqu’une version est
définitivement absente. La commande expire au plus tard dans la fenêtre
d’idempotence d’un jour des jobs. Utiliser des identifiants d’opération uniques.

Le fichier conserve des références opaques, une empreinte et les reçus chiffrés
en AES-256-GCM. Chaque écriture remplace atomiquement le fichier chiffré.
Les contenus et clés d’API restent dans leurs stockages d’origine. Un changement
de payload après la première tentative produit `conflict`. Après une réponse
perdue, la tentative suivante reprend l’identifiant d’idempotence initial.
Un état `expired` après une perte de réponse indique la fin des tentatives
locales. Vérifier l’état métier côté serveur avant de soumettre une autre opération.

La file peut retenir 128 entrées. Les entrées expirées depuis plus d’une
journée peuvent être libérées lors d’un ajout. Une sauvegarde de la clé avec
contrôle d’accès permet de reprendre après redémarrage. L’utilisation en
production demande de brancher la boucle de synchronisation, de choisir les
types permis et de vérifier la politique de stockage de chaque application.
