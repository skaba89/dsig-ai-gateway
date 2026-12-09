// Exemple exécutable côté serveur :
//   DSIG_GATEWAY_URL=http://127.0.0.1:18080 DSIG_GATEWAY_KEY=... node dist/examples/basic.js
import { GatewayClient, QuotaExceededError } from "../src/index.js";

const gw = GatewayClient.fromEnv();
try {
  const r = await gw.chat("Réponds en un mot : quelle est la capitale de la Guinée ?", { maxTokens: 16 });
  console.log(`${r.model} : ${r.text}`);
  const u = await gw.usage();
  for (const l of u.limits) console.log(`${l.counter} (${l.period}) : ${l.used}/${l.limit ?? "∞"}`);
} catch (e) {
  if (e instanceof QuotaExceededError) console.error(`quota épuisé, réessayer dans ${e.retryAfter} s`);
  else throw e;
}
