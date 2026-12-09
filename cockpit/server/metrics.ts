type Sample = { name: string; labels: Record<string, string>; value: number };

type Bound = { side: "atMost" | "over"; seconds: number };

export type Latency = {
  count: number;
  p50: Bound;
  p95: Bound;
  p99: Bound;
};

function parseMetrics(text: string): Sample[] {
  const samples: Sample[] = [];
  for (const line of text.split("\n")) {
    if (!line || line.startsWith("#")) continue;
    const metric = /^([a-zA-Z_:][\w:]*)(?:\{(.*)\})?\s+(\S+)/.exec(line);
    if (!metric?.[1] || metric[3] === undefined) continue;
    const value = Number(metric[3]);
    if (!Number.isFinite(value)) continue;
    const labels: Record<string, string> = Object.create(null);
    for (const label of (metric[2] ?? "").matchAll(/(\w+)="((?:[^"\\]|\\.)*)"/g)) {
      labels[label[1]!] = label[2]!;
    }
    samples.push({ name: metric[1], labels, value });
  }
  return samples;
}

function latency(samples: Sample[], name: string): Latency | null {
  // La Gateway publie les mêmes bornes cumulatives pour chaque route et modèle.
  const totals = new Map<number, number>();
  for (const { name: metric, labels, value } of samples) {
    if (metric !== `${name}_bucket`) continue;
    const seconds = labels.le === "+Inf" ? Infinity : Number(labels.le);
    if (seconds >= 0 && value >= 0) totals.set(seconds, (totals.get(seconds) ?? 0) + value);
  }
  const count = totals.get(Infinity);
  const finite = [...totals.entries()].filter(([seconds]) => Number.isFinite(seconds));
  finite.sort(([left], [right]) => left - right);
  const last = finite.at(-1);
  if (!count || !last) return null;

  let previous = 0;
  for (const [, cumulative] of finite) {
    if (cumulative < previous || cumulative > count) return null;
    previous = cumulative;
  }
  const bound = (quantile: number): Bound => {
    const bucket = finite.find(([, cumulative]) => cumulative >= Math.ceil(count * quantile));
    return bucket ? { side: "atMost", seconds: bucket[0] } : { side: "over", seconds: last[0] };
  };
  return { count, p50: bound(0.50), p95: bound(0.95), p99: bound(0.99) };
}

export function summarizeMetrics(text: string) {
  const samples = parseMetrics(text);
  const sum = (name: string, matches: (labels: Sample["labels"]) => boolean = () => true) =>
    samples.filter((s) => s.name === name && matches(s.labels)).reduce((acc, s) => acc + s.value, 0);
  const by = (name: string, label: string) => {
    const out: Record<string, number> = Object.create(null);
    for (const { name: metric, labels, value } of samples) {
      if (metric !== name) continue;
      const key = labels[label] ?? "?";
      out[key] = (out[key] ?? 0) + value;
    }
    return out;
  };
  return {
    http_requests: sum("dsig_http_requests_total"),
    http_5xx: sum("dsig_http_requests_total", (labels) => (labels.status ?? "").startsWith("5")),
    inference_by_outcome: by("dsig_inference_total", "outcome"),
    tokens_by_direction: by("dsig_tokens_total", "direction"),
    quota_rejections: sum("dsig_quota_rejections_total"),
    queue_depth: by("dsig_queue_depth", "state"),
    breakers_open: samples.filter((s) => s.name === "dsig_model_breaker_open" && s.value > 0)
      .flatMap((s) => s.labels.model ? [s.labels.model] : []),
    http_latency: latency(samples, "dsig_http_request_seconds"),
    inference_latency: latency(samples, "dsig_inference_seconds"),
  };
}
