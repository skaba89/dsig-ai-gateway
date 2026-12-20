# FINAL99 V7.2 — Valkey lease recovery

## Diagnostic et correctif

V6 a observé des baux de concurrence résiduels après une coupure de la liaison
Valkey. Le précédent pipeline supprimait le bail et modifiait les compteurs
sans vérifier si le bail avait déjà été soldé. Un rejeu après réponse perdue
pouvait ainsi appliquer le même delta deux fois. L'émission de l'événement et
la confirmation de la clé d'idempotence étaient séparées du règlement.

V7.2 conserve le contrat public et le TTL de sécurité de 900 s :

- Attribution atomique par UUID de bail, y compris si la réponse de réservation
  est perdue. Sans réservation confirmée, aucune nouvelle exécution.
- Règlement par Lua : vérification d'un bail non expiré, des compteurs et du
  type du flux avant mutation, correction des compteurs tenant/application,
  ajout éventuel au flux `usage:events`, confirmation/libération de la clé
  d'idempotence liée au propriétaire et fermeture du même bail. Un reçu
  temporaire porte l'empreinte du règlement ; rejeu identique sans mutation,
  conflit refusé. Pas de suppression globale ni de remise à zéro.
- Réconciliation opportuniste après reconnexion lors de la prochaine
  réservation/consultation d'usage du même tenant : uniquement les résultats
  déjà connus du processus. Lot de 16, maximum 1024 règlements mémorisés
  simultanément, expiration locale bornée. Aucun contenu de requête mémorisé.
- Annulation ou erreur avant exécution : remboursement seulement si le bail
  est encore présent et identifié. Une clé d'idempotence en attente ne donne
  plus droit à une exécution gratuite. La confirmation d'une clé appartenant
  à une autre réservation ne peut être écrasée par une ancienne.
- Aucune estimation arbitraire de l'issue d'un travail dont le processus est
  mort ou dont le bail a expiré : décompte initial conservé, expiration
  naturelle du bail. La correction tardive ne recrée pas de compteur négatif
  ou de bail. Le décompte créé après une estimation de zéro conserve un TTL.

## Preuves locales (candidat, sans production)

Serveur **Valkey 8.1.12 réel** compilé depuis le tag upstream `8.1.12`, commit
`38316e6c481cc6d265ab52482223c68f63f0ac30`. Instance TCP jetable, loopback,
aucune connexion à un VPS. Dépendances Python épinglées du dépôt.

| Contrôle | Résultat observé |
|---|---:|
| `tests/unit/test_quotas.py` (Lua fakeredis) | 18/18 |
| `tests/unit/test_real_stream.py` | 7/7 |
| `tests/integration/test_v72_valkey_recovery.py` (vrai Valkey) | 7/7 |
| Total | 32/32, 0 échec, 0 skip |
| Ruff sur fichiers modifiés | PASS |
| Bandit sur paquet quotas | PASS |

Tests réels : coupure TCP puis reconnexion en présence de baux actifs du
même tenant et d'un autre tenant ; succès ou échec dont la réponse du vrai
EVAL a été volontairement perdue ; 16 rejeux concurrents ; réservation à
réponse perdue sans travail exécuté ; refus d'une idempotence en attente ;
annulation ; arrêt brutal du processus par `os._exit` avec TTL raccourci à
3 s uniquement dans le processus de test et expiration observée sur Valkey.

Rejouer contre une base Valkey **exclusivement dédiée à la qualification** :

```bash
TEST_REDIS_URL=redis://127.0.0.1:6379/15 python -m pytest -m integration -q \
  tests/integration/test_v72_valkey_recovery.py
python -m pytest -q tests/unit/test_quotas.py tests/unit/test_real_stream.py
```

## Limites / décision

- Qualification ciblée PASS. Pas de GO Enterprise : la CI complète et le
  test d'endurance HTTP G21 sur le candidat consolidé restent requis.
- Cette réconciliation est locale au processus, pas un journal durable :
  après arrêt brutal, perte du stockage, expiration du bail ou saturation de
  la mémoire bornée, la réservation conservatrice n'est pas remboursée
  automatiquement. Un suivi opérationnel des messages `quota_recovery_*`
  est nécessaire. Le flux et les compteurs existants restent sujets aux
  garanties de durabilité/configuration du serveur Valkey.
- Le modèle de réservation reste fondé sur Valkey autonome (pas Redis
  Cluster); l'horloge des processus doit être synchronisée et la durée
  maximale du travail maîtrisée sous le TTL de 900 s. Aucun déploiement
  mixte de la logique de bail ancienne/nouvelle n'est qualifié. Les anciennes
  clés d'idempotence `1` confirmées dont le TTL restant dépasse 900 s sont
  reconnues ; une clé ambiguë de durée courte est refusée par prudence.
- Aucun redémarrage, écriture de configuration, copie de secret ou accès à
  la production n'a été effectué pendant cette qualification locale.
