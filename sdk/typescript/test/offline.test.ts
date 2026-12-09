import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";

import { DeadlineExceededError, GatewayClient, GatewayError } from "../src/index.js";
import { OfflineJobs } from "../src/offline.js";
import type { JobType, JobView } from "../src/types.js";

const request = {
  id: "request-01",
  type: "ml_classify",
  reference: "expense-record-9/v2",
  validForMs: 100_000,
} as const;
const job: JobView = {
  id: "returned-gateway-job", tenant: "tenant-01", type: request.type,
  status: "queued", priority: 5, attempts: 0, max_attempts: 3, created_at: "", updated_at: "",
};

async function fixture(t: TestContext) {
  const directory = await mkdtemp(join(tmpdir(), "dsig-offline-test-"));
  t.after(() => rm(directory, { force: true, recursive: true }));
  let time = 10_000;
  const key = randomBytes(32);
  const config = {
    key, directory, scope: "tenant-01/expense-app",
    allowedTypes: new Set<JobType>([request.type]),
    clock: () => time,
  };
  return { directory, config, queue: new OfflineJobs(config), tick: (ms: number) => { time += ms; } };
}

test("lost acknowledgement is replayed with one stable key after restarting", async (t) => {
  const { queue, config, directory } = await fixture(t);
  const keys: string[] = [];
  const jobs = new Map<string, JobView>();
  const gateway: Pick<GatewayClient, "submitJob"> = {
    async submitJob(_type, _payload, options) {
      const key = options?.idempotencyKey;
      assert.ok(key);
      keys.push(key);
      if (jobs.has(key)) return jobs.get(key)!;
      jobs.set(key, job);
      throw new Error("reply lost after server accepted job");
    },
  };
  await queue.enqueue(request);
  assert.equal((await readFile(join(directory, "outbox.bin"))).includes(Buffer.from(request.reference)), false);
  await assert.rejects(queue.replayNext(gateway, async () => ({ amount: 5, item: "source" })), /reply lost/);
  const restarted = new OfflineJobs(config);
  const output = await restarted.replayNext(gateway, async () => ({ item: "source", amount: 5 }));
  assert.deepEqual(output, { id: request.id, status: "sent", jobId: job.id });
  assert.equal(keys.length, 2);
  assert.equal(keys[0], keys[1]);
  assert.equal(jobs.size, 1);
  assert.equal((await restarted.enqueue(request)).jobId, job.id);
  assert.equal(await restarted.replayNext(gateway, async () => ({})), null);
});

test("a conflicting reference or changed source is never resubmitted", async (t) => {
  const { queue, config } = await fixture(t);
  let attempts = 0;
  const gateway = {
    async submitJob(): Promise<JobView> {
      attempts++;
      throw new Error("connection interrupted");
    },
  };
  await queue.enqueue(request);
  assert.equal((await queue.enqueue({ ...request, reference: "another-source" })).status, "conflict");
  await assert.rejects(queue.replayNext(gateway, async () => ({ amount: 12 })), /interrupted/);
  const result = await new OfflineJobs(config).replayNext(gateway, async () => ({ amount: 13 }));
  assert.equal(result?.status, "conflict");
  assert.equal(attempts, 1);
});

test("expiry avoids reading or submitting the job", async (t) => {
  const { queue, tick } = await fixture(t);
  await queue.enqueue({ ...request, validForMs: 100 });
  tick(100);
  const fail = async (): Promise<never> => assert.fail("expired request accessed underlying data");
  assert.equal((await queue.replayNext({ submitJob: fail }, fail))?.status, "expired");
});

test("the submission budget prevents an SDK HTTP retry after outbox expiry", async (t) => {
  const { queue, tick } = await fixture(t);
  let attempts = 0;
  const gateway = new GatewayClient({
    baseUrl: "http://gateway", apiKey: randomBytes(32).toString("hex"), timeoutMs: 2000, maxRetryWaitMs: 250,
    fetch: async () => {
      attempts++;
      return attempts === 1
        ? Response.json({ error: { code: "busy", message: "busy" } }, { status: 503 })
        : Response.json(job);
    },
  });
  await queue.enqueue({ ...request, validForMs: 100 });
  await assert.rejects(queue.replayNext(gateway, async () => ({ value: 3 })), DeadlineExceededError);
  tick(100);
  assert.equal((await queue.replayNext(gateway, async () => ({ value: 3 })))?.status, "expired");
  assert.equal(attempts, 1);
});

test("wrong key, wrong scope and corruption cannot expose or overwrite requests", async (t) => {
  const { queue, config, directory } = await fixture(t);
  await queue.enqueue(request);
  await assert.rejects(new OfflineJobs({ ...config, key: randomBytes(32) }).enqueue(request));
  await assert.rejects(new OfflineJobs({ ...config, scope: "tenant-02/expense-app" }).enqueue(request));
  const file = join(directory, "outbox.bin");
  const ciphertext = await readFile(file);
  ciphertext[30] = ciphertext[30]! ^ 1;
  await writeFile(file, ciphertext);
  await assert.rejects(new OfflineJobs(config).enqueue(request));
  assert.deepEqual(await readFile(file), ciphertext);
});

test("backpressure preserves requests and a concurrent enqueue cannot overwrite the receipt", async (t) => {
  const { queue } = await fixture(t);
  await Promise.all([queue.enqueue(request), queue.enqueue(request)]);
  const again = { ...request, id: "request-02" };
  const limit = { async submitJob(): Promise<JobView> { throw new GatewayError(429, "busy", "busy"); } };
  await assert.rejects(queue.replayNext(limit, async () => ({ value: 1 })), /busy/);
  const [submitted] = await Promise.all([
    queue.replayNext({ async submitJob() { return job; } }, async () => ({ value: 1 })),
    queue.enqueue(again),
  ]);
  assert.equal(submitted?.status, "sent");
  const conflict = { async submitJob(): Promise<JobView> { throw new GatewayError(409, "conflict", "conflict"); } };
  assert.equal((await queue.replayNext(conflict, async () => ({ value: 2 })))?.status, "conflict");
});

test("separate queue instances serialize writes to the same directory", async (t) => {
  const { queue, config } = await fixture(t);
  const other = new OfflineJobs(config);
  const second = { ...request, id: "request-02" };
  await Promise.all([queue.enqueue(request), other.enqueue(second)]);
  const gateway = { async submitJob() { return job; } };
  const firstReplay = await other.replayNext(gateway, async () => ({ value: 1 }));
  const secondReplay = await queue.replayNext(gateway, async () => ({ value: 2 }));
  assert.deepEqual(new Set([firstReplay?.id, secondReplay?.id]), new Set([request.id, second.id]));
  assert.equal(firstReplay?.status, "sent");
  assert.equal(secondReplay?.status, "sent");
});
