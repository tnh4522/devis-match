export type ActorRole = "sales" | "approver";

export interface DemoActor {
  id: string;
  role: ActorRole;
  label: string;
}

export const DEMO_ACTORS: DemoActor[] = [
  { id: "alice.sales", role: "sales", label: "Sales · alice.sales" },
  { id: "claire.sales", role: "sales", label: "Sales · claire.sales" },
  { id: "bob.approver", role: "approver", label: "Approver · bob.approver" },
];

export interface HealthResponse {
  status: string;
  database: string;
  erp_mode: "mock" | "odoo";
  ai_mode: "off" | "mock" | "gemini";
}

export interface Customer {
  id: string;
  display_name: string;
}

export interface ProductSummary {
  sku: string;
  name_fr: string;
  head: string;
  thread_mm: number;
  length_mm: number;
  grade: string;
  pack_qty: number;
  price_cents_box: number;
  currency: string;
}

export interface EvidenceItem {
  field: string;
  value: unknown;
  source_text: string;
  start: number;
  end: number;
  method: string;
}

export interface CandidateSummary {
  sku: string;
  name_fr: string;
  head: string;
  thread_mm: number;
  length_mm: number;
  grade: string;
  pack_qty: number;
  price_cents_box: number;
  status: string;
  score: number | null;
  score_source: string;
  rejection_reasons: string[];
}

export interface AttributeConflict {
  field: string;
  requested: string | number | null;
  alias_value: string | number | null;
  alias_sku: string;
}

export interface AiSuggestion {
  field?: string;
  value?: string | number | null;
  quote?: string;
  reason?: string;
}

export type RouteStatus =
  | "DRAFT"
  | "PACK_REVIEW"
  | "CLARIFY"
  | "CONFLICT"
  | "NO_MATCH"
  | "TECHNICAL_ERROR";

export type ConsentStatus = "NONE" | "ACCEPTED" | "REJECTED" | "INVALIDATED";

export interface LineDecision {
  id: number;
  rfq_line_id: number;
  line_no: number;
  request_fr: string;
  customer: string;
  customer_id: string;
  catalog_version: string;
  route: RouteStatus;
  reason_code: string;
  client_ref: string | null;
  sku: string | null;
  requested: number | null;
  pack_qty: number | null;
  boxes: number | null;
  proposed: number | null;
  extra: number | null;
  price_cents_box: number | null;
  total_cents: number | null;
  currency: string;
  approval_required: boolean;
  can_export: boolean;
  clarification_question_fr: string | null;
  evidence: EvidenceItem[];
  candidates: CandidateSummary[];
  rejected_candidates: CandidateSummary[];
  conflicts: AttributeConflict[];
  missing_fields: string[];
  ai_suggestions: AiSuggestion[];
  error_code: string | null;
  error_message: string | null;
}

export interface RfqLine {
  id: number;
  line_no: number;
  request_fr: string;
  version: number;
  overrides: Record<string, string | number | null> | null;
  consent_status: ConsentStatus;
  consented_qty: number | null;
  consent_source: string | null;
  ready_for_quote: boolean;
  effective_decision: LineDecision | null;
}

export interface QuoteSummary {
  id: number;
  quote_number: string;
  version: number;
  rfq_version: number;
  status: "PENDING_APPROVAL" | "APPROVED" | "SUPERSEDED" | "REJECTED";
  catalog_version_code: string;
  total_boxes: number;
  total_pieces: number;
  total_cents: number;
  currency: string;
  created_by: string;
  created_at: string;
  approved_by: string | null;
  approved_at: string | null;
  can_export: boolean;
}

export interface CatalogDriftItem {
  line_no: number;
  sku: string;
  field: string;
  snapshot_value: string | number | null;
  active_value: string | number | null;
  active_catalog_version: string;
}

export interface QuoteLine {
  id: number;
  line_no: number;
  rfq_line_id: number;
  source_decision_id: number;
  sku: string;
  name_fr: string;
  client_ref: string | null;
  requested_qty: number;
  pack_qty: number;
  boxes: number;
  delivered_qty: number;
  price_cents_box: number;
  total_cents: number;
  currency: string;
  pack_consent_event_id: number | null;
}

export interface QuoteDetail extends QuoteSummary {
  rfq_id: number;
  customer_id: string;
  customer_display_name: string;
  notes: string | null;
  catalog_drift: CatalogDriftItem[];
  export_block_reason: string | null;
  lines: QuoteLine[];
}

export interface MatchRun {
  id: number;
  rfq_id: number;
  catalog_version: string;
  config_name: string;
  config_version: string;
  is_initial: boolean;
  ai_mode: string;
  blocked_lines_count: number;
  can_export: boolean;
  created_at: string;
  decisions: LineDecision[];
}

export interface RfqDetail {
  id: number;
  customer_id: string;
  customer: string;
  catalog_version: string;
  source: string;
  raw_text: string;
  notes: string | null;
  version: number;
  blocked_lines_count: number;
  ready_for_quote: boolean;
  can_export: boolean;
  created_at: string;
  updated_at: string;
  lines: RfqLine[];
  latest_run: MatchRun | null;
  quotes: QuoteSummary[];
}

export interface RfqListItem {
  id: number;
  customer_id: string;
  customer: string;
  catalog_version: string;
  source: string;
  version: number;
  lines_count: number;
  blocked_lines_count: number;
  ready_for_quote: boolean;
  can_export: boolean;
  latest_quote_status: string | null;
  created_at: string;
}

export interface ReviewEvent {
  id: number;
  rfq_id: number;
  rfq_line_id: number | null;
  quote_id: number | null;
  event_type: string;
  actor: string;
  actor_role: string;
  reason: string;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  consent_source: string | null;
  consented_qty: number | null;
  consented_sku: string | null;
  created_at: string;
}

export interface XlsxPreviewLine {
  line_no: number;
  request_fr: string;
  excel_row: number;
}

export interface XlsxPreviewResponse {
  dry_run: true;
  filename: string;
  lines_count: number;
  lines: XlsxPreviewLine[];
}

export interface ValidationRowError {
  row?: number | null;
  column?: string | null;
  line_no?: number | null;
  source_text?: string | null;
  message?: string;
  reason?: string;
}

export type ErpExportStatus = "PENDING" | "SUCCEEDED" | "FAILED" | "UNKNOWN";

export type MockSimulateMode =
  | "success"
  | "reject"
  | "lost_response"
  | "lost_before_write"
  | "unit_piece_only";

export interface ErpExportRecord {
  id: number;
  quote_id: number;
  quote_version: number;
  target: "mock_erp" | "odoo";
  idempotency_key: string;
  payload_hash: string;
  payload: Record<string, unknown>;
  status: ErpExportStatus;
  remote_id: string | null;
  remote_state: string | null;
  remote_snapshot: Record<string, unknown> | null;
  reconciled_at: string | null;
  error_code: string | null;
  error_message: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
  replayed: boolean;
}
