import { createCipheriv, createDecipheriv, createHash, randomBytes, randomUUID } from "node:crypto";
import { mkdir, open, realpath, rename, rm } from "node:fs/promises";
import { join, resolve } from "node:path";

import { GatewayError, type GatewayClient } from "./index.js";
import type { JobType } from "./types.js";

const DAY_MS = 86_400_000;
const MAX_ENTRIES = 128;
const MAX_BYTES = 128 * 1024;
const ID = /^[A-Za-z0-9_-]{8,96}$/;
const REFERENCE = /^[A-Za-z0-9._:/-]{1,256}$/;
const FORMAT = "dsig-job-outbox-v1";
const activeWrites = new Map<string, Promise<unknown>>();

export type OfflineJobStatus = "pending" | "sent" | "expired" | "conflict" | "rejected";
export type OfflineRequest = Readonly<{
  id: string;
  type: JobType;
  reference: string;
  validForMs: number;
}>;
export type OfflineReceipt = Readonly<{ id: string; status: OfflineJobStatus; jobId?: string }>;

type Entry = {
  id: string;
  type: JobType;
  reference: string;
  validForMs: number;
  expiresAt: number;
  status: OfflineJobStatus;
  payloadHash?: string;
  jobId?: string;
};

function stablePayload(payload: Record<string, unknown>): string {
  return JSON.stringify(payload, (_, value: unknown) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([left], [right]) => left < right ? -1 : left > right ? 1 : 0))
      : value);
}

/**
 * Outbox chiffrée, réservée à un runtime Node et à un couple tenant/application.
 * La référence doit désigner une version immuable dans le stockage métier.
 */
export class OfflineJobs {
  private readonly directory: string;
  private readonly key: Buffer;
  private readonly aad: Buffer;
  private readonly types: ReadonlySet<JobType>;

  constructor(options: {
    directory: string;
    key: Uint8Array;
    scope: string;
    allowedTypes: ReadonlySet<JobType>;
    clock?: () => number;
  }) {
    if (options.key.length !== 32) throw new RangeError("Offline encryption requires a 32-byte key");
    if (!/^[a-z0-9][a-z0-9-]{1,62}\/[a-z0-9][a-z0-9-]{1,62}$/.test(options.scope)) {
      throw new RangeError("Offline scope must identify a tenant and application");
    }
    this.directory = resolve(options.directory);
    this.key = Buffer.from(options.key);
    this.aad = Buffer.from(`${FORMAT}\n${options.scope}`);
    this.types = new Set(options.allowedTypes);
    this.clock = options.clock ?? Date.now;
  }

  private readonly clock: () => number;

  private async run<T>(operation: (directory: string) => Promise<T>): Promise<T> {
    await mkdir(this.directory, { recursive: true, mode: 0o700 });
    const directory = await realpath(this.directory);
    const previous = activeWrites.get(directory) ?? Promise.resolve();
    const result = previous.then(() => operation(directory));
    const complete = result.catch(() => undefined);
    activeWrites.set(directory, complete);
    try {
      return await result;
    } finally {
      if (activeWrites.get(directory) === complete) activeWrites.delete(directory);
    }
  }

  private async load(directory: string): Promise<Entry[]> {
    let handle;
    try {
      handle = await open(join(directory, "outbox.bin"), "r");
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return [];
      throw error;
    }
    let packed: Buffer;
    try {
      const { size } = await handle.stat();
      if (size < 29 || size > MAX_BYTES) throw new Error("Invalid offline store size");
      packed = await handle.readFile();
    } finally {
      await handle.close();
    }
    const decipher = createDecipheriv("aes-256-gcm", this.key, packed.subarray(0, 12));
    decipher.setAAD(this.aad);
    decipher.setAuthTag(packed.subarray(12, 28));
    const plain = Buffer.concat([decipher.update(packed.subarray(28)), decipher.final()]);
    return JSON.parse(plain.toString("utf8")) as Entry[];
  }

  private async save(directory: string, entries: Entry[]): Promise<void> {
    const iv = randomBytes(12);
    const cipher = createCipheriv("aes-256-gcm", this.key, iv);
    cipher.setAAD(this.aad);
    const ciphertext = Buffer.concat([cipher.update(JSON.stringify(entries)), cipher.final()]);
    const packed = Buffer.concat([iv, cipher.getAuthTag(), ciphertext]);
    if (packed.length > MAX_BYTES) throw new Error("Offline store is full");
    const temporary = join(directory, `.outbox-${randomUUID()}.tmp`);
    try {
      const handle = await open(temporary, "wx", 0o600);
      try {
        await handle.writeFile(packed);
        await handle.sync();
      } finally {
        await handle.close();
      }
      await rename(temporary, join(directory, "outbox.bin"));
    } finally {
      await rm(temporary, { force: true });
    }
  }

  enqueue(request: OfflineRequest): Promise<OfflineReceipt> {
    return this.run(async (directory) => {
      const { id, reference, type, validForMs } = request;
      if (!ID.test(id) || !REFERENCE.test(reference) || !this.types.has(type)) {
        throw new RangeError("Offline job ID, reference or type is invalid");
      }
      if (!Number.isSafeInteger(validForMs) || validForMs <= 0 || validForMs > DAY_MS) {
        throw new RangeError("Offline TTL must fit the Gateway's one-day idempotency window");
      }
      const entries = await this.load(directory);
      const now = this.clock();
      const prior = entries.find((entry) => entry.id === id);
      if (prior) {
        if (prior.reference !== reference || prior.type !== type || prior.validForMs !== validForMs) {
          return { id, status: "conflict" };
        }
        return { id, status: prior.status === "pending" && now >= prior.expiresAt ? "expired" : prior.status,
          jobId: prior.jobId };
      }
      const retained = entries.filter((entry) => now < entry.expiresAt + DAY_MS);
      if (retained.length >= MAX_ENTRIES) throw new Error("Offline store is full");
      await this.save(directory, [
        ...retained, { id, reference, type, validForMs, expiresAt: now + validForMs, status: "pending" },
      ]);
      return { id, status: "pending" };
    });
  }

  replayNext(
    gateway: Pick<GatewayClient, "submitJob">,
    loadPayload: (reference: string) => Promise<Record<string, unknown> | null>,
  ): Promise<OfflineReceipt | null> {
    return this.run(async (directory) => {
      const entries = await this.load(directory);
      const entry = entries.find((item) => item.status === "pending");
      if (!entry) return null;
      const finish = async (status: OfflineJobStatus, jobId?: string): Promise<OfflineReceipt> => {
        entry.status = status;
        entry.jobId = jobId;
        await this.save(directory, entries);
        return { id: entry.id, status, jobId };
      };
      if (this.clock() >= entry.expiresAt) return finish("expired");
      if (!this.types.has(entry.type)) return finish("rejected");
      const source = await loadPayload(entry.reference);
      if (source === null) return finish("conflict");
      const payload = stablePayload(source);
      if (this.clock() >= entry.expiresAt) return finish("expired");
      const hash = createHash("sha256").update(payload).digest("hex");
      if (entry.payloadHash && entry.payloadHash !== hash) return finish("conflict");
      if (!entry.payloadHash) {
        entry.payloadHash = hash;
        await this.save(directory, entries);
      }
      const idempotencyKey = createHash("sha256").update(this.aad).update("\0").update(entry.id).digest("hex");
      const timeoutMs = Math.floor(entry.expiresAt - this.clock());
      if (timeoutMs < 1) return finish("expired");
      let job;
      try {
        job = await gateway.submitJob(entry.type, JSON.parse(payload), { idempotencyKey, timeoutMs });
      } catch (error) {
        if (error instanceof GatewayError && error.status === 409) return finish("conflict");
        if (error instanceof GatewayError && error.status >= 400 && error.status < 500
            && ![408, 425, 429].includes(error.status)) return finish("rejected");
        throw error;
      }
      return finish("sent", job.id);
    });
  }
}
