# Observabilité (V17)

Overlay **désactivé par défaut** (`compose.observability.yaml`). Rien n'est publié hors de 127.0.0.1.

| Composant | Image | Limite mémoire |
|---|---|---|
| Prometheus | prom/prometheus:v3.16.0 | 256 Mio |
| Alertmanager | prom/alertmanager:v0.35.1 | 64 Mio |
| node_exporter | prom/node-exporter:v1.13.1 | 64 Mio |

Coût : **+384 Mio de limites + 3 × 64 Mio de marge** au budget `scripts/membudget.py`
(à recalculer avant toute activation sur le VPS ; ne pas activer si le budget passe NO-GO).

## Activation (sur décision de l'exploitant)

```bash
printf '%s' "<jeton BotFather>" > secrets/telegram_bot_token && chmod 600 secrets/telegram_bot_token   # facultatif
TELEGRAM_CHAT_ID=<id> bash scripts/32-observability.sh up
ssh -L 19090:127.0.0.1:19090 <vps>     # consultation de Prometheus
```

Sans Telegram, les alertes restent visibles dans Alertmanager. Le garde-fou mémoire peut notifier :
`NOTIFY_CMD="bash scripts/30-notify.sh"` (jeton lu depuis un fichier, jamais en argument ni dans un journal).

## Alertes (deploy/observability/alerts.yml)

Hôte : MemoireDisponibleBasse, PressionMemoire, CPUSature, DisqueBas.
Passerelle : GatewayInjoignable, Erreurs5xx, LatenceInferenceElevee, DisjoncteurModeleOuvert,
FileEnRetard, TravauxEnLettreMorte, RefusDeQuotaFrequents.

Vérifiées en CI : `promtool check rules`, `promtool test rules` (tests unitaires d'alertes),
`promtool check config`, `amtool check-config`. Le test `test_g20_observability.py` fait aussi tourner les vrais
Prometheus et Alertmanager contre une passerelle en marche : collecte avec la clé dédiée, alerte, message,
retour à la normale. Délais raccourcis, moteur et serveur Telegram simulés.
**Non vérifié** : réception réelle d'un message Telegram, fonctionnement sur le VPS.

## Logs et corrélation

Logs JSON structurés de la passerelle ; `X-Request-ID` propagé (ou généré) et repris dans les
évènements d'usage (V12). Aucune donnée de prompt n'est journalisée.
