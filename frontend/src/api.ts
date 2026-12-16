import type {
  BenchmarkRunListItem,
  BenchmarkSummary,
  CompareModelResult,
  Customer,
  DemoActor,
  ErpExportRecord,
  HealthResponse,
  MatchRun,
  MockSimulateMode,
  ModelsListResponse,
  ProductSummary,
  QuoteDetail,
  ReviewEvent,
  RfqDetail,
  RfqListItem,
  ValidationRowError,
  XlsxPreviewResponse,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/+$/, "") || "/api";

export class ApiError extends Error {
  status: number;
  code?: string;
  errors?: ValidationRowError[];
  data: Record<string, unknown>;

  constructor(status: number, message: string, data: Record<string, unknown> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = typeof data.code === "string" ? data.code : undefined;
    this.errors = Array.isArray(data.errors) ? (data.errors as ValidationRowError[]) : undefined;
    this.data = data;
  }
}

function actorHeaders(actor?: DemoActor): Record<string, string> {
  if (!actor) return {};
  return {
    "X-Actor-Id": actor.id,
    "X-Actor-Role": actor.role,
  };
}

async function parseError(res: Response): Promise<ApiError> {
  let payload: Record<string, unknown> = {};
  try {
    const parsed: unknown = await res.json();
    if (parsed && typeof parsed === "object") {
      payload = parsed as Record<string, unknown>;
    }
  } catch {
    // Non-JSON error body; keep status text fallback.
  }
  let message = `Request failed with HTTP ${res.status}.`;
  if (typeof payload.detail === "string") {
    message = payload.detail;
  } else if (Array.isArray(payload.detail) && payload.detail.length > 0) {
    const first = payload.detail[0] as { msg?: string; loc?: unknown[] };
    const loc = Array.isArray(first.loc) ? first.loc.join(".") : "";
    message = first.msg ? (loc ? `${loc}: ${first.msg}` : first.msg) : message;
  }
  return new ApiError(res.status, message, payload);
}

async function requestJson<T>(
  path: string,
  options: {
    method?: string;
    body?: unknown;
    actor?: DemoActor;
  } = {},
): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...actorHeaders(options.actor),
  };
  let body: BodyInit | undefined;
  if (options.body !== undefined) {
    if (options.body instanceof FormData) {
      body = options.body;
    } else {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(options.body);
    }
  }
  const res = await fetch(`${API_BASE}${path}`, {
    method: options.method || "GET",
    headers,
    body,
  });
  if (!res.ok) {
    throw await parseError(res);
  }
  return (await res.json()) as T;
}

export function getHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/health");
}

export function listCustomers(): Promise<Customer[]> {
  return requestJson<Customer[]>("/customers");
}

export function listProducts(query?: string): Promise<ProductSummary[]> {
  const qs = query && query.trim() ? `?q=${encodeURIComponent(query.trim())}` : "";
  return requestJson<ProductSummary[]>(`/products${qs}`);
}

export function listRfqs(): Promise<RfqListItem[]> {
  return requestJson<RfqListItem[]>("/rfqs?limit=50");
}

export function getRfq(rfqId: number): Promise<RfqDetail> {
  return requestJson<RfqDetail>(`/rfqs/${rfqId}`);
}

export function getRfqEvents(rfqId: number): Promise<ReviewEvent[]> {
  return requestJson<ReviewEvent[]>(`/rfqs/${rfqId}/events`);
}

export function createRfq(payload: {
  customer_id: string;
  lines?: string[];
  raw_text?: string;
  source?: "text" | "xlsx" | "api";
  notes?: string | null;
  smart_email_parsing?: boolean;
}): Promise<RfqDetail> {
  return requestJson<RfqDetail>("/rfqs", { method: "POST", body: payload });
}

export function getRfqTemplateUrl(): string {
  return `${API_BASE}/rfqs/xlsx-template`;
}

export function previewRfqXlsx(
  customerId: string,
  file: File,
): Promise<XlsxPreviewResponse> {
  const fd = new FormData();
  fd.append("customer_id", customerId);
  fd.append("dry_run", "true");
  fd.append("file", file);
  return requestJson<XlsxPreviewResponse>("/rfqs/import-xlsx", { method: "POST", body: fd });
}

export function importRfqXlsx(
  customerId: string,
  file: File,
  notes?: string,
): Promise<RfqDetail> {
  const fd = new FormData();
  fd.append("customer_id", customerId);
  fd.append("dry_run", "false");
  if (notes && notes.trim()) {
    fd.append("notes", notes.trim());
  }
  fd.append("file", file);
  return requestJson<RfqDetail>("/rfqs/import-xlsx", { method: "POST", body: fd });
}

export function analyzeRfq(
  rfqId: number,
  options: { refresh_catalog?: boolean; config_name?: string } = {},
): Promise<MatchRun> {
  const body: Record<string, unknown> = {
    refresh_catalog: Boolean(options.refresh_catalog),
  };
  if (options.config_name) {
    body.config_name = options.config_name;
  }
  return requestJson<MatchRun>(`/rfqs/${rfqId}/analyze`, {
    method: "POST",
    body,
  });
}

export interface LineReviewPayload {
  expected_version: number;
  reason: string;
  overrides?: {
    client_ref?: string;
    head?: "CHC" | "TH" | "FHC";
    thread_mm?: number;
    length_mm?: number;
    grade?: "A2" | "A4";
    requested?: number;
  } | null;
  forced_sku?: string | null;
}

export function submitLineReview(
  lineId: number,
  payload: LineReviewPayload,
  actor: DemoActor,
): Promise<RfqDetail> {
  return requestJson<RfqDetail>(`/lines/${lineId}/reviews`, {
    method: "POST",
    body: payload,
    actor,
  });
}

export function submitPackConsent(
  lineId: number,
  payload: {
    expected_version: number;
    accepted: boolean;
    consented_qty?: number | null;
    consent_source: string;
    reason: string;
  },
  actor: DemoActor,
): Promise<RfqDetail> {
  return requestJson<RfqDetail>(`/lines/${lineId}/pack-consents`, {
    method: "POST",
    body: payload,
    actor,
  });
}

export function createQuote(
  rfqId: number,
  payload: { expected_version: number; notes?: string | null },
  actor: DemoActor,
): Promise<QuoteDetail> {
  return requestJson<QuoteDetail>(`/rfqs/${rfqId}/quotes`, {
    method: "POST",
    body: payload,
    actor,
  });
}

export function getQuote(quoteId: number): Promise<QuoteDetail> {
  return requestJson<QuoteDetail>(`/quotes/${quoteId}`);
}

export function approveQuote(
  quoteId: number,
  payload: { expected_version: number; reason: string },
  actor: DemoActor,
): Promise<QuoteDetail> {
  return requestJson<QuoteDetail>(`/quotes/${quoteId}/approve`, {
    method: "POST",
    body: payload,
    actor,
  });
}

export async function downloadQuoteXlsx(quoteId: number, actor: DemoActor): Promise<void> {
  const res = await fetch(`${API_BASE}/quotes/${quoteId}/xlsx`, {
    headers: actorHeaders(actor),
  });
  if (!res.ok) {
    throw await parseError(res);
  }
  const blob = await res.blob();
  const disposition = res.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="([^"]+)"/i);
  const filename = match ? match[1] : `quote-${quoteId}.xlsx`;
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export function listQuoteErpExports(
  quoteId: number,
  actor: DemoActor,
): Promise<ErpExportRecord[]> {
  return requestJson<ErpExportRecord[]>(`/quotes/${quoteId}/erp-exports`, { actor });
}

export function createErpExport(
  quoteId: number,
  payload: {
    idempotency_key?: string;
    external_reference?: string;
    simulate?: MockSimulateMode;
  },
  actor: DemoActor,
): Promise<ErpExportRecord> {
  return requestJson<ErpExportRecord>(`/quotes/${quoteId}/erp-exports`, {
    method: "POST",
    body: payload,
    actor,
  });
}

export function reconcileErpExport(
  exportId: number,
  actor: DemoActor,
): Promise<ErpExportRecord> {
  return requestJson<ErpExportRecord>(`/erp-exports/${exportId}/reconcile`, {
    method: "POST",
    actor,
  });
}


export function listModels(): Promise<ModelsListResponse> {
  return requestJson<ModelsListResponse>("/models");
}

export function compareExtractors(payload: {
  text: string;
  models?: string[];
  customer_id?: string;
}): Promise<{ text: string; results: CompareModelResult[] }> {
  return requestJson<{ text: string; results: CompareModelResult[] }>("/extract/compare", {
    method: "POST",
    body: payload,
  });
}

export function classifyEmail(raw_text: string): Promise<{
  classifier: string;
  latency_ms: number;
  lines: Array<{ line_no: number; text: string; intent: string; confidence: number | null }>;
}> {
  return requestJson("/extract/classify-email", { method: "POST", body: { raw_text } });
}

export function getRfqExtractionReportUrl(rfqId: number, format: "json" | "csv"): string {
  return `${API_BASE}/rfqs/${rfqId}/extraction-report?format=${format}`;
}

export function listBenchmarkReports(): Promise<{ runs: BenchmarkRunListItem[] }> {
  return requestJson<{ runs: BenchmarkRunListItem[] }>("/reports/benchmarks");
}

export function getBenchmarkReport(runId: string): Promise<BenchmarkSummary> {
  return requestJson<BenchmarkSummary>(`/reports/benchmarks/${encodeURIComponent(runId)}`);
}

export function getBenchmarkAssetUrl(runId: string, filename: string): string {
  return `${API_BASE}/reports/benchmarks/${encodeURIComponent(runId)}/assets/${encodeURIComponent(filename)}`;
}

export function getBenchmarkDownloadUrl(runId: string, fmt: "md" | "html"): string {
  return `${API_BASE}/reports/benchmarks/${encodeURIComponent(runId)}/download/${fmt}`;
}
