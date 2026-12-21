// Généré par scripts/gen_sdk_types.py depuis docs/openapi.json — ne pas modifier.

export interface AdminDocument {
  collection: string;
  created_at: string;
  filename: string;
  id: string;
  mime_type: string;
  size_bytes: number;
  status: string;
}

export interface AdminDocumentList {
  documents: AdminDocument[];
  tenant: string;
}

export interface AdminJob {
  attempts: number;
  created_at: string;
  id: string;
  priority: number;
  status: string;
  type: string;
  updated_at: string;
}

export interface AdminJobList {
  jobs: AdminJob[];
  scope?: string;
  tenant: string;
}

export interface AnalysisCheck {
  detail: string;
  name: string;
  ok: boolean;
}

export interface AuditEntry {
  action: string;
  actor: string;
  id: number;
  occurred_at: string;
  request_id?: string | null;
  target?: string | null;
}

export interface AuditList {
  entries: AuditEntry[];
  tenant: string;
}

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

export interface ConfigView {
  allowed_models: string[];
  body_limit_bytes: number;
  database_enabled: boolean;
  default_model: string;
  host_reserve_mib: number;
  max_tokens_cap: number;
  max_wait_s: number;
  max_waiters: number;
  min_interval_s: number;
  num_ctx: number;
  openapi_exposed: boolean;
  profile: string;
  queue_enabled: boolean;
  quotas_enabled: boolean;
  rag_enabled: boolean;
  request_timeout_s: number;
}

export interface CredentialInfo {
  app: string;
  expires_at?: string | null;
  id: string;
  scopes: string[];
  status: string;
}

export interface DeleteResult {
  deleted_chunks: number;
  document_id: string;
}

export interface DocumentAnalysis {
  checks?: AnalysisCheck[];
  extraction: OcrResult;
  fields?: ExtractedField[];
  kind: string;
  kind_confidence: number;
  review_reasons?: string[];
  signals?: string[];
}

export type EngineState = "up" | "down" | "unknown";

export interface ExtractedField {
  alternate_readings?: FieldReading[];
  confidence: number;
  evidence: string;
  method?: string | null;
  name: string;
  ocr_confidence?: number | null;
  origin?: string;
  page: number;
  review_reasons?: string[];
  value: string;
}

export interface FieldReading {
  evidence: string;
  method?: string;
  ocr_confidence?: number | null;
  page: number;
  value?: string | null;
}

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

export interface OcrAmountWord {
  box: number[];
  confidence?: number | null;
  field: string;
  method?: string;
  text: string;
}

export interface OcrLineCheck {
  amount_word?: OcrAmountWord | null;
  confidence?: number | null;
  line: number;
  method?: string;
  primary_confidence: number;
  text: string;
}

export interface OcrPage {
  confidence?: number | null;
  line_checks?: OcrLineCheck[];
  method: string;
  number: number;
  tables?: OcrTable[];
  text: string;
}

export interface OcrResult {
  document_id?: string | null;
  languages?: string[];
  mime_type: string;
  pages: OcrPage[];
  warnings?: string[];
}

export interface OcrTable {
  name?: string | null;
  rows: Array<Array<string | null>>;
}

export interface OrganizationView {
  applications: string[];
  credentials: CredentialInfo[];
  tenant: string;
}

export interface QualityAssessment {
  checks_passed: string[];
  checks_skipped: string[];
  corrected_fields: string[];
  decision: string;
  document_sha256?: string | null;
  evaluated_on: string;
  human_validation_required?: boolean;
  issues: QualityIssueView[];
  policy_fingerprint: string;
  previous_digest?: string | null;
  validated_fields: string[];
}

export interface QualityCandidate {
  confidence: number;
  evidence_sha256?: string | null;
  field: string;
  method?: string | null;
  origin: string;
  page?: number | null;
  raw: string;
}

export interface QualityCorrection {
  evidence_sha256: string;
  field: string;
  page: number;
  raw: string;
}

export interface QualityDecisionCreate {
  acknowledged?: string[];
  approve: boolean;
  digest: string;
  reason_code?: string | null;
}

export interface QualityDecisionView {
  acknowledged: string[];
  decided_at: string;
  decision: string;
  digest: string;
  dossier_id: string;
  issue_codes: string[];
  policy_id: string;
  reason_code: string;
  report_decision: string;
  reviewer: string;
  submitted_by: string;
}

export interface QualityDossier {
  assessment: QualityAssessment;
  digest: string;
  id: string;
  is_current?: boolean;
  policy_id: string;
  reference: string;
  submitted_at: string;
  submitted_by: string;
  version: number;
}

export interface QualityDossierCreate {
  candidates: QualityCandidate[];
  corrections?: QualityCorrection[];
  document_sha256?: string | null;
  policy_id: string;
  previous_digest?: string | null;
  reference: string;
  upstream_flags?: string[];
  version: number;
}

export interface QualityDossierHistory {
  decisions: QualityDecisionView[];
  dossier: QualityDossier;
}

export interface QualityEvidenceRef {
  confidence?: number | null;
  evidence_sha256?: string | null;
  method?: string | null;
  origin: string;
  page: number | null;
}

export interface QualityIssueView {
  code: string;
  field: string | null;
  id: string;
  severity: string;
  sources: QualityEvidenceRef[];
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
  grounded?: boolean | null;
  grounding_issues?: string[];
  insufficient_information: boolean;
  model?: string | null;
  prompt_version?: string | null;
  request_id?: string | null;
}

export interface RagQuery {
  collection?: string;
  min_score?: number;
  mode?: string;
  question: string;
  top_k?: number;
}

export interface SecurityCheck {
  detail: string;
  id: string;
  ok: boolean;
}

export interface SecurityView {
  checks: SecurityCheck[];
  tenant: string;
}

export interface StructuredMessage {
  content: string;
  role: string;
}

export interface StructuredRequest {
  instructions: string;
  json_schema: Record<string, unknown>;
  max_tokens?: number;
  messages: StructuredMessage[];
  model?: string | null;
  schema_id: string;
  schema_version: number;
}

export interface StructuredResponse {
  data: Record<string, unknown>;
  model: string;
  request_id?: string | null;
  schema_id: string;
  schema_version: number;
  usage?: Usage;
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
