import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { GatewayClient } from "../src/index.js";

const { DSIG_QUALITY_URL, DSIG_QUALITY_PRODUCER_KEY, DSIG_QUALITY_REVIEWER_KEY } = process.env;
assert.ok(DSIG_QUALITY_URL && DSIG_QUALITY_PRODUCER_KEY && DSIG_QUALITY_REVIEWER_KEY);
const producer = new GatewayClient({ baseUrl: DSIG_QUALITY_URL, apiKey: DSIG_QUALITY_PRODUCER_KEY });
const reviewer = new GatewayClient({ baseUrl: DSIG_QUALITY_URL, apiKey: DSIG_QUALITY_REVIEWER_KEY });
const values = {
  numero: "SYNTHETIQUE-01", date_document: new Date().toISOString().slice(0, 10), devise: "GNF",
  montant_ht: "1250000", tva: "225000", montant_ttc: "1475000",
};
const submission = {
  reference: randomUUID(), version: 1, policy_id: "kora-finance.invoice",
  candidates: Object.entries(values).map(([field, raw]) => ({ field, raw, origin: "ocr" as const, confidence: 99 })),
};
const dossier = await producer.qualitySubmit(submission);
assert.deepEqual(await producer.qualitySubmit(submission), dossier);
assert.deepEqual(await reviewer.qualityDossier(dossier.id), dossier);
const decision = await reviewer.qualityDecide(dossier.id, {
  digest: dossier.digest,
  approve: true,
  acknowledged: dossier.assessment.issues.map((point) => point.id),
});
assert.equal(decision.decision, "approved");
assert.deepEqual(await reviewer.qualityHistory(dossier.id), { dossier, decisions: [decision] });
console.log("TypeScript SDK verified the quality lifecycle over HTTP.");
