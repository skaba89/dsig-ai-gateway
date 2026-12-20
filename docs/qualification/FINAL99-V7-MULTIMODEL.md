# FINAL99 V7.2 — installed-model qualification (08, 10, 11)

## Scope and evidence

This work adds model-store compatibility and a **real executable** CPU-only benchmark.
It neither changes the production model registry nor promotes any model to the active router.
No model accuracy or performance claim can be made from mocked HTTP tests.
The VPS campaign must produce `MULTIMODEL_BENCHMARK.json` before deciding any fallback.

The five allowed models are `gsp-qwen3:1.7b`, `qwen3:0.6b`, `qwen3:1.7b`,
`qwen3:4b` and `qwen3:8b`. They run **one after another**, never together. The
historical GSP corpus of 100 cases is a known regression corpus, not an independent holdout.
All five models receive the same prompt generation options and strict historical JSON scoring.
The raw scores are deliberately separate from hybrid/BQE qualification; a model can be
technically measurable yet inaccurate. A model's `PASS` here means a complete technical
measurement with zero transport/protocol errors, not business approval or a 100/100 score.

## Verified staging (no model pulls)

```bash
python3 scripts/qualification/v7_model_store.py \
  --source dsig-ai-gateway-ollama-1 --model gsp-qwen3:1.7b \
  --destination "$WORK/models" --output "$REPORT/model-copy.json"
```

The destination and report must not exist. The copy stage must be on a filesystem with at
least 8 GiB reserve after each blob. This command uses only read-only Docker inspect and
`docker cp` against the known production Ollama container. It reads no unrelated environment
values and does not invoke Ollama on production. It supports:

- V1: `manifests/registry.ollama.ai/library/<model>/<tag>` regular file.
- V2: `manifests-v2/ollama.com/library/<model>/<tag>` symbolic link pointing precisely to
  `../../../../blobs/sha256-<64 lowercase hex characters>`. The pointed-to manifest blob
  must match that digest. No arbitrary symlink targets or V2-to-V1 fallback after corruption.
- The referenced OCI `config` and `layers` blobs must be regular files and agree with the
  declared byte size and SHA-256. A malformed manifest, unknown model tag, missing blob,
  conflicting digest size, duplicate JSON key or unsafe source path blocks qualification.

For gateway qualification, mount/copy this fresh stage into a new candidate-owned model
volume. Do not mount the production volume, even read-only, into a writable test container.

## Real isolated benchmark on VPS

Run from the pinned candidate checkout, as root on the intended Linux VPS. Requirements:
local Docker, cgroup v2 with `memory.peak`, `nsenter`, at least four schedulable CPUs and
adequate disk/RAM; both named production containers must already be healthy. Run only
when no other inference qualification is active. The V7 orchestration should supply its
own campaign lock in addition to the script's local multimodel lock.

```bash
python3 scripts/qualification/v7_multimodel.py \
  --source dsig-ai-gateway-ollama-1 \
  --output "$REPORT/MULTIMODEL_BENCHMARK.json" --repeat 3
```

The report must be a new file within an existing qualification report directory.
To measure a subset (for example after reviewing a failed heavy-model stage), select
`--models qwen3:4b,qwen3:8b` and choose a new output file. A successful subset has verdict
`MEASURED_SUBSET`, not the complete five-model verdict `MEASURED`. Any missing/failed
technical benchmark yields `NO-GO`; do not combine reports from different corpus,
commit, image, model digest or generation configurations as equivalent evidence.
The JSON is checkpointed after each model (and again in the final cleanup), with 100-case
coverage and missing executions explicit. Progress lines carry only the model and synthetic
case IDs, not generated text or secret material.

Each iteration copies only one selected model into a temporary bind directory controlled
by the qualification. A fresh container is created from the exact **local image ID** used
by the production Ollama container, using `--pull=never`; no registry pull is attempted.
Its network mode is `none`, no ports are published, and the HTTP worker enters the verified
isolated network namespace via a pinned descriptor. The worker refuses the host namespace
or any namespace with an interface other than loopback. Before inference, it checks that
exactly the chosen model is listed with the expected manifest digest and no model is loaded.
The runner never sends an inference to production.

| Model | Memory limit | CPU limit |
|---|---:|---:|
| GSP Qwen3 1.7B | 4 GiB | 2 CPUs |
| Qwen3 0.6B | 3 GiB | 2 CPUs |
| Qwen3 1.7B | 4 GiB | 2 CPUs |
| Qwen3 4B | 6 GiB | 2 CPUs |
| Qwen3 8B | 10 GiB | 2 CPUs |

Limits are **candidate budgets**, not measured requirements or production settings. Candidate
swap is disabled. `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1` and a small bounded
queue are enforced. The benchmark checks a 3 GiB host RAM reserve and requires the candidate's
full memory limit in addition to that reserve before startup. It checks the source/gateway
health, IDs, images, start times and restart counts while copying and during inference,
checks candidate cgroup OOM events, and aborts the entire campaign on a production or
resource safety breach. Only the exact UUID-labelled candidate container and its own
anonymous volumes are removed; the fresh model staging directory is removed only after
candidate cleanup. Existing named volumes and production resources are never deleted.
An indeterminate cleanup is a blocking safety failure. A forced SIGKILL or VPS outage
cannot be handled in Python; any remaining UUID-labelled resources must be reviewed before
another run. Never use global prune commands.

## Report contract

- Root: schema version, candidate commit, dataset SHA-256, generation options, selected
  models, production snapshots, technical verdict and any incident.
- Per model: exact manifest SHA-256 and verified blob digests/sizes, local image ID,
  source layout, technical status, candidate cleanup and isolation evidence.
- Performance: cold request (verified empty residency) then warm concurrency 1 and 2,
  each with `repeat` batches and fixed synthetic prompt; P50/P95/P99/max by nearest-rank
  quantile, latency, first visible-token time (TTFT), generated-token throughput computed
  from Ollama's `eval_count/eval_duration`, and load duration. Very small sample counts
  make P95/P99 essentially maxima; not production capacity or tail-latency guarantees.
- Accuracy: strict typed JSON equality on all 100 distinct raw GSP cases, category counts,
  failed/missing/error denominator remains 100, model output parse failure counts as
  incorrect (not accepted), transport/protocol failure as technical error. Latency/TTFT/
  throughput summaries across successful requests supplement the fixed-prompt groups.
- Resources: cgroup peak bytes, CPU use and mean cores, OOM/OOM-kill counters, configured
  limits, final container state. The benchmark is direct Ollama HTTP only. Keep the
  separate `phase8b_performance_gate.py` for end-to-end Gateway HTTP/streaming, tenant
  admission and SLO evidence. Model benchmarking is not enterprise GO.

## Local verification

```bash
ruff check scripts/qualification/v7_model_store.py scripts/qualification/v7_multimodel.py \
  tests/unit/test_v7_multimodel.py
python -m pytest -q tests/unit/test_v7_multimodel.py
```

Tests exercise actual filesystem copies and SHA-256 checks with synthetic V1/V2 stores,
linked-manifest corruption, unsafe link targets, duplicate JSON keys, refusal to overwrite
an existing directory, isolation guards, sample completeness, strict scoring and streaming
metric decoding with controlled fixture streams. They make no production or Docker calls.
Real model and resource measurements are a **separate VPS gate**, not fabricated here.
