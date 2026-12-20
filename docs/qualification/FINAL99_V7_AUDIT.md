# FINAL99 V7.2 — audit et qualification

Référence vérifiée : main d7ce7d632895318cc12bcb05504a18c8217d8645
(fusions #143–145). Production protégée par le SHA
79c05ff63a5992e4af270dcae8190fe3f0d5e497, sans déploiement.

## Preuves antérieures fournies par l'opérateur (V6)

Rapport : /opt/dsig-perf-demo/reports/phase8b-final99-20261220T063718Z-CAPlUU.
Candidat local b783fd911c0b0b342a67c6d0fe5a1c635276c355.
Brut 63/100, hybride 94/100, extraction 14/20, autres catégories 80/80 ;
aucune erreur technique des 200 évaluations. HTTP 19/19, TTFT SSE médian 163 ms,
P95 HTTP chaud 2,788 s et P95 streaming chaud 3,663 s (un utilisateur),
pic Ollama 2,90 Gio. Production saine, aucun redémarrage signalé.
Ces preuves ne constituent pas une qualification du commit V7.2.

## Protocole V7.2

- Le corpus historique de 100 constitue désormais une régression (holdout exposé).
  Le benchmark brut reste distinct ; aucune obligation artificielle de 100/100 brut.
- Le corpus nouveau, figé avant son premier examen, mesure séparément erreurs,
  couverture, abstentions, sécurité et exactitude. Après une analyse exploratoire,
  toute nouvelle exécution de ce même corpus est une régression et non un holdout
  aveugle. Une troisième épreuve indépendante est recommandée avant GO.
- Le script impose le SHA exact du code intégré, pas un patch local silencieux.
- Qualifier les cinq modèles l'un après l'autre, uniquement depuis les blobs locaux
  vérifiés. Aucune activation automatique des modèles lourds dans le routeur.
- Les mêmes tests d'intégration doivent passer sans skip, avec PostgreSQL et Valkey
  jetables. La qualification de G20, G21, OCR et isolation multitenant est incluse.
- Le test GSP doit pointer exclusivement vers une recette synthétique autorisée.
  L'intégration réelle de données financières nécessite une approbation explicite
  et un contrat de données fiable. Ne pas écrire de paiements.

## Exécution sur le VPS

Après intégration et revue de l'ensemble des PR, télécharger le script depuis
**le même commit GitHub** que celui à tester ; utiliser un SHA complet, pas main
flottant. Par exemple, depuis le VPS (jamais dans le checkout de production) :

```bash
SHA=<SHA_CONSOLIDE_REVU>
test "${#SHA}" -eq 40
D=$(mktemp -d /root/dsig-v7-launch-XXXXXX)
git init -q "$D"
git -C "$D" remote add origin https://github.com/skaba89/dsig-ai-gateway.git
git -C "$D" fetch --no-tags origin "$SHA"
git -C "$D" show "$SHA:scripts/dsig_phase8b_qualification_v7.sh" > "$D/dsig_phase8b_qualification_v7.sh"
chmod 700 "$D/dsig_phase8b_qualification_v7.sh"
bash "$D/dsig_phase8b_qualification_v7.sh" --sha "$SHA" --stage all
```

Le script affiche le répertoire de rapport. Pour reprendre :

```bash
bash "$D/dsig_phase8b_qualification_v7.sh" --sha "$SHA" --report "$REPORT" --stage integration
bash "$D/dsig_phase8b_qualification_v7.sh" --sha "$SHA" --report "$REPORT" --stage historical
bash "$D/dsig_phase8b_qualification_v7.sh" --sha "$SHA" --report "$REPORT" --stage independent
bash "$D/dsig_phase8b_qualification_v7.sh" --sha "$SHA" --report "$REPORT" --stage runtime
bash "$D/dsig_phase8b_qualification_v7.sh" --sha "$SHA" --report "$REPORT" --stage multimodel
```

Un premier passage static est requis. ALLOW_PULL=1 autorise les images jetables
manquantes ; pas de téléchargement de modèles. Le runtime et le multimodèle
ne sont jamais exécutés en parallèle. Le script ne modifie aucun fichier ni
conteneur de production. Il peut créer des images, conteneurs, réseaux et volumes
jetables nommés exclusivement pour le candidat ; seul leur nettoyage est autorisé.

## Reprise stricte

Le dossier est privé (mode 0700, root). Le SHA du code, empreinte du lanceur,
arbre Git, jeux de données, versions Python et dépendances, et OCR sont dans
current/. Les étapes static, integration, historical, independent ne sont
réutilisées que si leur clé de dépendances correspond et les empreintes des
preuves correspondent au manifeste. L'intégration dépend aussi des IDs exacts
des images PG/Valkey/Prometheus/Alertmanager, et du PASS static. Les tentatives
antérieures sont archivées. Les phases runtime, multimodel et gsp ne sont jamais
réutilisées automatiquement : leur environnement dynamique doit être vérifié à
nouveau. Les marqueurs sont des reçus locaux de qualification, non des signatures
ni une défense contre un administrateur root malveillant.

## Verdict

NO-GO Enterprise tant que toutes les preuves du candidat consolidé, les
contrôles CI/revues, la qualification multimodèle et GSP autorisée ne sont
pas disponibles. Les 50 scénarios originaux absents restent NOT_EXECUTED.
Aucun déploiement automatique. Un PASS de script par étape n'est pas un GO.
