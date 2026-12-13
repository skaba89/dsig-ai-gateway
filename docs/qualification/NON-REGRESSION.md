# Non-régression des applications DSIG (Q06)

Outil : `nonregression.py` (`snapshot` / `compare`), cibles :
`state/qualification-apps.json` (local, hors dépôt ; modèle :
[`apps.example.json`](../../tests/qualification/apps.example.json)).
Sondes **légères** : 10 GET par URL à 1 req/s. Ce n'est pas un test de charge.

## Applications couvertes

| Application | Projet(s) Compose | Sondes HTTP |
|---|---|---|
| Kora Finance | `kora` (6 conteneurs) | site public |
| Kora démo | `kora-demo` (5) | `127.0.0.1:8500` |
| Gestion Scolaire Pro | `gestion-scolaire-pro` (7) | site public |
| MineFleet 360 | `minefleet` (3) | site public + `127.0.0.1:8200/api/v1/health` |
| CodeRoute Guinée | `coderoute-prod` (4) | site public + `/health` |
| GeoVision | `geovision` (1) | site public + `127.0.0.1:8400` |
| DSIG Consulting | `dsig-public`, `dsig-rec`, `dsig-prod-candidate` (3) | site public |
| Proxy Caddy | `vps-proxy` (1) | santé du conteneur |

Les API sans route de santé publique sont suivies par l'état `healthy` et le
compteur de redémarrages Docker.

## Critères d'échec

Une application échoue si, pendant que l'IA tourne :

- un de ses conteneurs s'arrête, perd l'état `healthy` ou redémarre ;
- une sonde réussit moins souvent qu'en référence ;
- la latence p95 dépasse **à la fois** 1,5 × la référence et la référence + 0,15 s.

Un nouvel OOM noyau fait échouer toutes les applications.

## Référence mesurée le 2026-12-08 à 20:04 UTC, IA arrêtée

Preuve : [`evidence/nonreg-baseline-20261208T200415Z.json`](evidence/nonreg-baseline-20261208T200415Z.json).

| Application | Conteneurs | Sonde | OK | p50 | p95 |
|---|---|---|---|---|---|
| Kora Finance | 6 en marche | site | 10/10 | 0,645 s | 1,058 s |
| Kora démo | 5 en marche | 8500 | 10/10 | 0,046 s | 0,165 s |
| Gestion Scolaire Pro | 7 en marche | site | 10/10 | 0,032 s | 0,055 s |
| MineFleet 360 | 3 en marche | site / API | 10/10 · 10/10 | 0,636 / 0,007 s | 0,885 / 0,023 s |
| CodeRoute Guinée | 4 en marche | site / health | 10/10 · 10/10 | 0,022 / 0,063 s | 0,764 / 0,784 s |
| GeoVision | 1 en marche | site / 8400 | 10/10 · 10/10 | 0,045 / 0,005 s | 0,199 / 0,015 s |
| DSIG Consulting | 3 en marche | site | 10/10 | 0,036 s | 0,149 s |

Hôte au moment de la mesure : 5 939 Mio disponibles, 6 OOM depuis le démarrage.

Certains domaines incluent une résolution DNS externe (p50 ≈ 0,64 s).
La première requête TLS gonfle la p95 de CodeRoute. C'est pourquoi le critère
combine un ratio et une tolérance absolue.

## Mesures pendant l'IA (2026-12-12)

| Essai | Modèle | Verdict | Dépassements |
|---|---|---|---|
| 07:06 UTC | qwen3:0.6b (49 s) | FAIL | CodeRoute, GeoVision (latence p95) |
| 22:01 UTC | qwen3:0.6b | FAIL | CodeRoute (latence p95) |
| 22:32 UTC | qwen3:1.7b | PASS | aucun |
| 23:09 UTC | bge-m3 | PASS | aucun |

Aucune application indisponible : 10/10 réponses partout. La p95 porte sur
10 requêtes, donc sur la plus lente. IA arrêtée, celle de CodeRoute a déjà
atteint 0,60 s à 22:34 : le bruit de fond suffit à expliquer ces écarts, sans
que l'effet de l'IA puisse être exclu. Le seuil n'a pas été relevé.
