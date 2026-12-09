"""Exemple exécutable côté serveur.

    DSIG_GATEWAY_URL=http://127.0.0.1:18080 DSIG_GATEWAY_KEY=... python sdk/python/examples/basic.py
"""
from dsig_gateway import GatewayClient, QuotaExceededError

with GatewayClient.from_env() as gw:
    try:
        r = gw.chat("Réponds en un mot : quelle est la capitale de la Guinée ?", max_tokens=16)
        print(f"{r['model']} : {r['text']}")
        for limit in gw.usage()["limits"]:
            print(f"{limit['counter']} ({limit['period']}) : {limit['used']}/{limit.get('limit') or '∞'}")
    except QuotaExceededError as e:
        print(f"quota épuisé, réessayer dans {e.retry_after} s")
