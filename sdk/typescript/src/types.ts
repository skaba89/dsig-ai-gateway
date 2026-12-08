// Généré par scripts/gen_sdk_types.py depuis docs/openapi.json — ne pas modifier.

export type BreakerState = "closed" | "open" | "half_open";

export interface ChatRequest {
  max_tokens?: number;
  model?: string | null;
  prompt: string;
}

export interface ChatResponse {
  model: string;
  request_id?: string | null;
  text: string;
  usage?: Usage;
}

export interface Citation {
  chunk_id: string;
  document_id: string;
  excerpt: string;
  page?: number | null;
  score: number;
}

export type EngineState = "up" | "down" | "unknown";

export interface IngestResult {
  chunks: number;
  created: boolean;
  document_id: string;
}

export interface JobCreate {
  idempotency_key?: string | null;
  max_attempts?: number;
  payload?: Record<string, unknown>;
  priority?: number;
  ttl_seconds?: number;
  type: JobType;
}

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled" | "dead_lettered";

export type JobType = "ocr" | "rag_ingest" | "ml_forecast" | "ml_classify" | "ml_anomaly" | "ml_optimize" | "stt" | "tts" | "vision";

export interface JobView {
  attempts: number;
  created_at: string;
  error?: string | null;
  id: string;
  max_attempts: number;
  priority: number;
  result?: Record<string, unknown> | null;
  status: JobStatus;
  tenant: string;
  type: JobType;
  updated_at: string;
}

export interface ModelInfo {
  breaker?: BreakerState;
  enabled: boolean;
  engine: string;
  fallback?: string | null;
  installed?: boolean | null;
  licence: string;
  memory_mib: number;
  name: string;
  tasks: string[];
}

export interface ModelList {
  default_model: string;
  engine_state: EngineState;
  models: ModelInfo[];
}

export interface OcrPage {
  confidence?: number | null;
  method: string;
  number: number;
  text: string;
}

export interface OcrResult {
  document_id?: string | null;
  languages?: string[];
  mime_type: string;
  pages: OcrPage[];
  warnings?: string[];
}

export interface QuotaLimit {
  counter: string;
  limit?: number | null;
  period: string;
  used: number;
}

export interface RagAnswer {
  answer: string;
  citations: Citation[];
  insufficient_information: boolean;
  model?: string | null;
  prompt_version?: string | null;
  request_id?: string | null;
}

export interface RagQuery {
  collection?: string;
  min_score?: number;
  question: string;
  top_k?: number;
}

export interface Usage {
  completion_tokens?: number | null;
  duration_ms?: number | null;
  prompt_tokens?: number | null;
}

export interface UsageView {
  app: string;
  limits: QuotaLimit[];
  plan: string;
  tenant: string;
}
