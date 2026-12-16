import { useCallback, useEffect, useMemo, useState } from "react";
import {
  analyzeRfq,
  ApiError,
  getRfq,
  getRfqEvents,
  getRfqExtractionReportUrl,
  listProducts,
  submitLineReview,
  submitPackConsent,
  type LineReviewPayload,
} from "../api";
import { EvidenceText } from "../components/EvidenceText";
import {
  AlertOctagonIcon,
  AlertTriangleIcon,
  ArrowRightIcon,
  CheckCircleIcon,
  CopyIcon,
  InfoIcon,
  RefreshIcon,
} from "../components/Icons";
import {
  consentBadgeClass,
  formatEurFromCents,
  formatInt,
  formatTimestamp,
  routeBadgeClass,
} from "../format";
import type {
  DemoActor,
  ProductSummary,
  ReviewEvent,
  RfqDetail,
  RfqLine,
  RouteStatus,
} from "../types";

interface LineReviewPageProps {
  rfqId: number;
  actor: DemoActor;
  onNavigateQuotes: () => void;
  onNavigateHome: () => void;
}

type FilterKey = "ALL" | "BLOCKED" | RouteStatus;

const ROUTE_FILTERS: FilterKey[] = [
  "ALL",
  "BLOCKED",
  "PACK_REVIEW",
  "CONFLICT",
  "CLARIFY",
  "NO_MATCH",
  "DRAFT",
];

function summarizeJson(obj: Record<string, unknown> | null): string {
  if (!obj) return "—";
  const entries = Object.entries(obj).filter(([, v]) => v !== null && v !== undefined);
  if (entries.length === 0) return "—";
  return entries.map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(", ");
}

function formatEvidenceValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object" && !Array.isArray(value)) {
    const rec = value as Record<string, unknown>;
    if (typeof rec.pack_qty === "number" && typeof rec.price_cents_box === "number") {
      const currency = typeof rec.currency === "string" ? rec.currency : "EUR";
      return `${rec.pack_qty} pcs/box · ${(rec.price_cents_box / 100).toFixed(2)} ${currency}/box`;
    }
    return summarizeJson(rec);
  }
  return String(value);
}

export function LineReviewPage({
  rfqId,
  actor,
  onNavigateQuotes,
  onNavigateHome,
}: LineReviewPageProps) {
  const [rfq, setRfq] = useState<RfqDetail | null>(null);
  const [events, setEvents] = useState<ReviewEvent[]>([]);
  const [products, setProducts] = useState<ProductSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const [filter, setFilter] = useState<FilterKey>("ALL");
  const [selectedLineId, setSelectedLineId] = useState<number | null>(null);

  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [conflictBanner, setConflictBanner] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<number | null>(null);

  // Override / exception resolution form state
  const [ovHead, setOvHead] = useState("");
  const [ovThread, setOvThread] = useState("");
  const [ovLength, setOvLength] = useState("");
  const [ovGrade, setOvGrade] = useState("");
  const [ovRequested, setOvRequested] = useState("");
  const [skuSearch, setSkuSearch] = useState("");
  const [forcedSku, setForcedSku] = useState("");
  const [reviewReason, setReviewReason] = useState("");

  // Pack consent form state
  const [consentSource, setConsentSource] = useState("");
  const [consentedQty, setConsentedQty] = useState("");
  const [consentReason, setConsentReason] = useState("");

  const loadAll = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [detail, audit] = await Promise.all([getRfq(rfqId), getRfqEvents(rfqId)]);
      setRfq(detail);
      setEvents(audit);
      setConflictBanner(null);
      setSelectedLineId((prev) => {
        if (prev && detail.lines.some((ln) => ln.id === prev)) return prev;
        const firstBlocked = detail.lines.find((ln) => !ln.ready_for_quote);
        return (firstBlocked ?? detail.lines[0])?.id ?? null;
      });
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load RFQ.");
    } finally {
      setLoading(false);
    }
  }, [rfqId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    listProducts()
      .then(setProducts)
      .catch(() => setProducts([]));
  }, []);

  const selectedLine: RfqLine | null = useMemo(() => {
    if (!rfq || selectedLineId === null) return null;
    return rfq.lines.find((ln) => ln.id === selectedLineId) ?? null;
  }, [rfq, selectedLineId]);

  // Reset per-line forms when switching selected line or when line version updates.
  useEffect(() => {
    if (!selectedLine) return;
    const dec = selectedLine.effective_decision;
    const ov = selectedLine.overrides ?? {};
    setOvHead(typeof ov.head === "string" ? ov.head : "");
    setOvThread(typeof ov.thread_mm === "number" ? String(ov.thread_mm) : "");
    setOvLength(typeof ov.length_mm === "number" ? String(ov.length_mm) : "");
    setOvGrade(typeof ov.grade === "string" ? ov.grade : "");
    setOvRequested(typeof ov.requested === "number" ? String(ov.requested) : "");
    setForcedSku(typeof ov._forced_sku === "string" ? ov._forced_sku : "");
    setSkuSearch("");
    setReviewReason("");

    setConsentedQty(dec?.proposed ? String(dec.proposed) : "");
    setConsentSource(selectedLine.consent_source ?? "");
    setConsentReason("");
  }, [selectedLine?.id, selectedLine?.version, selectedLine?.effective_decision?.proposed]);

  const filteredLines = useMemo(() => {
    if (!rfq) return [];
    return rfq.lines.filter((ln) => {
      if (filter === "ALL") return true;
      if (filter === "BLOCKED") return !ln.ready_for_quote;
      return ln.effective_decision?.route === filter;
    });
  }, [rfq, filter]);

  const blockedLines = useMemo(
    () => (rfq ? rfq.lines.filter((ln) => !ln.ready_for_quote) : []),
    [rfq],
  );

  const countForFilter = (key: FilterKey): number => {
    if (!rfq) return 0;
    if (key === "ALL") return rfq.lines.length;
    if (key === "BLOCKED") return blockedLines.length;
    return rfq.lines.filter((ln) => ln.effective_decision?.route === key).length;
  };

  const filteredProducts = useMemo(() => {
    const q = skuSearch.trim().toLowerCase();
    if (!q) return products;
    return products.filter(
      (p) => p.sku.toLowerCase().includes(q) || p.name_fr.toLowerCase().includes(q),
    );
  }, [products, skuSearch]);

  const isSales = actor.role === "sales";

  const handleApiError = (err: unknown) => {
    setSuccessMsg(null);
    if (err instanceof ApiError) {
      if (err.status === 409 && err.code === "VERSION_CONFLICT") {
        setConflictBanner(err.message);
        setErrorMsg(null);
      } else {
        setErrorMsg(err.message);
      }
    } else {
      setErrorMsg("Unexpected error communicating with the API.");
    }
  };

  const handleRefreshCatalog = async () => {
    if (!rfq) return;
    setBusy(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      await analyzeRfq(rfq.id, { refresh_catalog: true });
      await loadAll();
      setSuccessMsg("Re-analyzed against the currently active catalog version.");
    } catch (err) {
      handleApiError(err);
    } finally {
      setBusy(false);
    }
  };

  const handleSaveReview = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!rfq || !selectedLine) return;
    if (reviewReason.trim().length < 3) {
      setErrorMsg("Please enter a review reason (at least 3 characters).");
      return;
    }

    const overrides: NonNullable<LineReviewPayload["overrides"]> = {};
    if (ovHead === "CHC" || ovHead === "TH" || ovHead === "FHC") overrides.head = ovHead;
    if (ovThread.trim()) overrides.thread_mm = Number(ovThread);
    if (ovLength.trim()) overrides.length_mm = Number(ovLength);
    if (ovGrade === "A2" || ovGrade === "A4") overrides.grade = ovGrade;
    if (ovRequested.trim()) overrides.requested = Number(ovRequested);

    const payload: LineReviewPayload = {
      expected_version: rfq.version,
      reason: reviewReason.trim(),
      overrides: Object.keys(overrides).length > 0 ? overrides : null,
      forced_sku: forcedSku.trim() ? forcedSku.trim() : null,
    };

    if (!payload.overrides && !payload.forced_sku) {
      setErrorMsg("Specify at least one attribute override or select a manual SKU.");
      return;
    }

    setBusy(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const updated = await submitLineReview(selectedLine.id, payload, actor);
      setRfq(updated);
      setEvents(await getRfqEvents(rfq.id));
      setConflictBanner(null);
      setSuccessMsg(`Saved review on line #${selectedLine.line_no} (RFQ is now v${updated.version}).`);
    } catch (err) {
      handleApiError(err);
    } finally {
      setBusy(false);
    }
  };

  const handlePackConsent = async (accepted: boolean) => {
    if (!rfq || !selectedLine) return;
    if (consentSource.trim().length < 3) {
      setErrorMsg("Enter the customer consent source (e.g., email timestamp or phone call).");
      return;
    }
    const reasonText =
      consentReason.trim() ||
      (accepted
        ? `Customer accepted ${consentedQty} pcs (whole-box rounding).`
        : "Customer declined whole-box rounding proposal.");

    setBusy(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const updated = await submitPackConsent(
        selectedLine.id,
        {
          expected_version: rfq.version,
          accepted,
          consented_qty: accepted ? Number(consentedQty) : null,
          consent_source: consentSource.trim(),
          reason: reasonText,
        },
        actor,
      );
      setRfq(updated);
      setEvents(await getRfqEvents(rfq.id));
      setConflictBanner(null);
      setSuccessMsg(
        accepted
          ? `Recorded customer consent (${consentedQty} pcs) on line #${selectedLine.line_no}.`
          : `Recorded customer rejection on line #${selectedLine.line_no}; line remains blocked.`,
      );
    } catch (err) {
      handleApiError(err);
    } finally {
      setBusy(false);
    }
  };

  const handleCopyQuestion = async (lineId: number, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(lineId);
      window.setTimeout(() => setCopiedId(null), 2000);
    } catch {
      setCopiedId(null);
    }
  };

  const handleJumpNextBlocked = () => {
    if (blockedLines.length === 0) return;
    const idx = blockedLines.findIndex((ln) => ln.id === selectedLineId);
    const next = blockedLines[(idx + 1) % blockedLines.length];
    setFilter("ALL");
    setSelectedLineId(next.id);
    setErrorMsg(null);
  };

  if (loading && !rfq) {
    return <div className="card">Loading RFQ #{rfqId}...</div>;
  }

  if (!rfq) {
    return (
      <div className="card">
        <div className="alert alert-error">
          <div className="alert-body">
            <AlertOctagonIcon className="icon" />
            <span>{errorMsg || `RFQ #${rfqId} could not be loaded.`}</span>
          </div>
        </div>
        <button type="button" className="btn" onClick={onNavigateHome}>
          Back to New Request
        </button>
      </div>
    );
  }

  const dec = selectedLine?.effective_decision ?? null;
  const lineEvents = selectedLine
    ? events.filter((ev) => ev.rfq_line_id === selectedLine.id || ev.rfq_line_id === null)
    : events;
  const showGradeHelpers =
    isSales &&
    dec !== null &&
    (dec.missing_fields.includes("grade") || dec.conflicts.some((c) => c.field === "grade"));

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">
            RFQ #{rfq.id} · {rfq.customer}
          </h1>
          <p className="page-subtitle" data-testid="rfq-meta">
            Catalog <strong className="mono">{rfq.catalog_version}</strong> · RFQ version{" "}
            <strong className="mono">v{rfq.version}</strong> · Source{" "}
            <span className="mono">{rfq.source}</span> · Created {formatTimestamp(rfq.created_at)}
          </p>
        </div>
        <div className="btn-row">
          {blockedLines.length > 0 && (
            <button type="button" className="btn btn-sm" onClick={handleJumpNextBlocked}>
              Next Blocked ({blockedLines.length})
            </button>
          )}
          <button type="button" className="btn btn-sm" onClick={() => void loadAll()} disabled={busy}>
            <RefreshIcon className="icon" />
            Reload
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void handleRefreshCatalog()}
            disabled={busy}
          >
            Refresh Catalog &amp; Re-analyze
          </button>
          <a
            className="btn btn-sm"
            href={getRfqExtractionReportUrl(rfq.id, "csv")}
            download
          >
            Extraction CSV
          </a>
          <a
            className="btn btn-sm"
            href={getRfqExtractionReportUrl(rfq.id, "json")}
            target="_blank"
            rel="noreferrer"
          >
            Extraction JSON
          </a>
          <button type="button" className="btn btn-primary" onClick={onNavigateQuotes}>
            Go to Quote &amp; Export
            <ArrowRightIcon className="icon" />
          </button>
        </div>
      </div>

      {rfq.ready_for_quote ? (
        <div className="alert alert-success" data-testid="rfq-status-banner">
          <div className="alert-body">
            <CheckCircleIcon className="icon" />
            <span>
              <strong>Ready for quote snapshot:</strong> All {rfq.lines.length} line
              {rfq.lines.length === 1 ? "" : "s"} are resolved and valid against the active catalog.
            </span>
          </div>
          <button type="button" className="btn btn-sm btn-success" onClick={onNavigateQuotes}>
            Proceed to Quote
          </button>
        </div>
      ) : (
        <div className="alert alert-warn" data-testid="rfq-status-banner">
          <div className="alert-body">
            <AlertTriangleIcon className="icon" />
            <span>
              <strong>Blocked:</strong> {rfq.blocked_lines_count} of {rfq.lines.length} line
              {rfq.lines.length === 1 ? "" : "s"}{" "}
              {rfq.blocked_lines_count === 1 ? "requires" : "require"} action before a quote
              snapshot can be created.
            </span>
          </div>
        </div>
      )}

      {conflictBanner && (
        <div className="alert alert-error" role="alert" data-testid="version-conflict-banner">
          <div className="alert-body">
            <AlertOctagonIcon className="icon" />
            <div>
              <strong>Version conflict (HTTP 409):</strong> {conflictBanner} Your edits were not
              saved. Reload the latest version before trying again.
            </div>
          </div>
          <button type="button" className="btn btn-sm" onClick={() => void loadAll()}>
            Reload Latest Version
          </button>
        </div>
      )}

      {errorMsg && (
        <div className="alert alert-error" role="alert" data-testid="review-error">
          <div className="alert-body">
            <AlertOctagonIcon className="icon" />
            <span>{errorMsg}</span>
          </div>
          <button
            type="button"
            className="alert-close"
            aria-label="Dismiss error"
            onClick={() => setErrorMsg(null)}
          >
            ×
          </button>
        </div>
      )}

      {successMsg && (
        <div className="alert alert-success" role="status" data-testid="review-success">
          <div className="alert-body">
            <CheckCircleIcon className="icon" />
            <span>{successMsg}</span>
          </div>
          <button
            type="button"
            className="alert-close"
            aria-label="Dismiss message"
            onClick={() => setSuccessMsg(null)}
          >
            ×
          </button>
        </div>
      )}

      <div className="filter-bar" role="group" aria-label="Filter lines">
        {ROUTE_FILTERS.map((key) => {
          const count = countForFilter(key);
          const label = key === "ALL" ? "All" : key === "BLOCKED" ? "Blocked" : key;
          return (
            <button
              key={key}
              type="button"
              className={`filter-pill ${filter === key ? "active" : ""}`}
              onClick={() => setFilter(key)}
            >
              {label} ({count})
            </button>
          );
        })}
      </div>

      <div className="grid-review">
        <div className="line-rail-sticky">
          <div className="line-list" data-testid="line-list">
            {filteredLines.length === 0 ? (
              <div className="card muted">No lines match this filter.</div>
            ) : (
              filteredLines.map((line) => {
                const d = line.effective_decision;
                const isSelected = line.id === selectedLineId;
                const tone = line.ready_for_quote
                  ? "ready"
                  : d?.route === "CONFLICT"
                    ? "conflict"
                    : "blocked";
                return (
                  <button
                    key={line.id}
                    type="button"
                    data-testid={`line-item-${line.line_no}`}
                    className={`line-item ${tone} ${isSelected ? "selected" : ""}`}
                    onClick={() => {
                      setSelectedLineId(line.id);
                      setErrorMsg(null);
                    }}
                  >
                    <div className="line-item-top">
                      <strong className="mono">#{line.line_no}</strong>
                      <div className="btn-row" style={{ gap: 4 }}>
                        {d && <span className={routeBadgeClass(d.route)}>{d.route}</span>}
                        {d?.route === "PACK_REVIEW" && (
                          <span className={consentBadgeClass(line.consent_status)}>
                            {line.consent_status}
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="line-item-text">{line.request_fr}</div>
                    <div className="line-item-meta">
                      <span className="mono">{d?.sku || "No SKU selected"}</span>
                      <strong>{formatEurFromCents(d?.total_cents)}</strong>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>

        <div>
          {!selectedLine || !dec ? (
            <div className="card muted">Select a line to inspect its evidence and matching state.</div>
          ) : (
            <>
              <div className="card" data-testid="line-detail-card">
                <div className="card-title">
                  <span>
                    Line #{selectedLine.line_no} ·{" "}
                    <span className="mono muted">line v{selectedLine.version}</span>
                  </span>
                  <div className="btn-row">
                    <span className={routeBadgeClass(dec.route)} data-testid="detail-route">
                      {dec.route}
                    </span>
                    <span className="badge badge-slate mono">{dec.reason_code}</span>
                    <span
                      className={`badge ${selectedLine.ready_for_quote ? "badge-emerald" : "badge-amber"}`}
                    >
                      {selectedLine.ready_for_quote ? "READY" : "BLOCKED"}
                    </span>
                  </div>
                </div>

                <div className="field-group">
                  <span className="field-label">
                    Original French text (verbatim, color-coded evidence spans)
                  </span>
                  <EvidenceText
                    text={selectedLine.request_fr}
                    evidence={dec.evidence}
                    negatedSpans={
                      Array.isArray(dec.ai_trace?.raw_spans)
                        ? (
                            dec.ai_trace.raw_spans as Array<{
                              label: string;
                              start: number;
                              end: number;
                              text: string;
                              confidence?: number | null;
                            }>
                          ).filter((s) => s.label === "NEGATED_ATTR")
                        : undefined
                    }
                    ambiguousMaterialSpans={
                      Array.isArray(dec.ai_trace?.raw_spans)
                        ? (
                            dec.ai_trace.raw_spans as Array<{
                              label: string;
                              start: number;
                              end: number;
                              text: string;
                              confidence?: number | null;
                            }>
                          ).filter((s) => s.label === "MATERIAL_AMBIG")
                        : undefined
                    }
                  />
                  {dec.ai_trace && typeof dec.ai_trace.model === "string" && (
                    <div className="ai-trace-bar">
                      <span>
                        Model: <strong>{String(dec.ai_trace.model)}</strong>
                      </span>
                      {typeof dec.ai_trace.latency_ms === "number" && (
                        <span>· {dec.ai_trace.latency_ms.toFixed(1)} ms</span>
                      )}
                      {typeof dec.ai_trace.calibration_version === "string" && (
                        <span>· {dec.ai_trace.calibration_version}</span>
                      )}
                      {Array.isArray(dec.ai_trace.abstained_fields) &&
                        dec.ai_trace.abstained_fields.length > 0 && (
                          <span className="badge badge-amber">
                            Abstained: {(dec.ai_trace.abstained_fields as string[]).join(", ")}
                          </span>
                        )}
                    </div>
                  )}
                </div>

                <div className="grid-metrics" style={{ marginTop: 14 }}>
                  <div className={`metric-tile ${dec.sku ? "metric-tile--accent" : ""}`}>
                    <div className="metric-label">Matched SKU</div>
                    <div className="metric-value mono" data-testid="detail-sku">
                      {dec.sku || "—"}
                    </div>
                  </div>
                  <div className="metric-tile">
                    <div className="metric-label">Requested (orig.)</div>
                    <div className="metric-value" data-testid="detail-requested">
                      {formatInt(dec.requested, "pcs")}
                    </div>
                  </div>
                  <div className="metric-tile">
                    <div className="metric-label">Proposed</div>
                    <div className="metric-value" data-testid="detail-proposed">
                      {formatInt(dec.proposed, "pcs")}
                    </div>
                  </div>
                  <div className="metric-tile">
                    <div className="metric-label">Extra pieces</div>
                    <div className="metric-value" data-testid="detail-extra">
                      {dec.extra !== null && dec.extra !== undefined
                        ? dec.extra > 0
                          ? `+${dec.extra} pcs`
                          : "0 pcs"
                        : "—"}
                    </div>
                  </div>
                  <div className="metric-tile">
                    <div className="metric-label">Boxes × Pack</div>
                    <div className="metric-value">
                      {dec.boxes && dec.pack_qty ? `${dec.boxes} × ${dec.pack_qty}` : "—"}
                    </div>
                  </div>
                  <div className="metric-tile">
                    <div className="metric-label">Box Price (HT)</div>
                    <div className="metric-value">{formatEurFromCents(dec.price_cents_box)}</div>
                  </div>
                  <div className="metric-tile">
                    <div className="metric-label">Line Total (HT)</div>
                    <div className="metric-value" data-testid="detail-total">
                      {formatEurFromCents(dec.total_cents)}
                    </div>
                  </div>
                  <div className="metric-tile">
                    <div className="metric-label">Consented Qty</div>
                    <div className="metric-value" data-testid="detail-consented">
                      {formatInt(selectedLine.consented_qty, "pcs")}
                    </div>
                  </div>
                </div>

                {dec.conflicts.length > 0 && (
                  <div className="alert alert-error" style={{ marginTop: 14 }} data-testid="conflict-panel">
                    <div style={{ width: "100%" }}>
                      <strong>Specification conflict against customer alias</strong>
                      <div className="table-wrap" style={{ marginTop: 8 }}>
                        <table>
                          <thead>
                            <tr>
                              <th>Attribute</th>
                              <th>Customer request</th>
                              <th>Alias value</th>
                              <th>Alias SKU</th>
                            </tr>
                          </thead>
                          <tbody>
                            {dec.conflicts.map((cf, idx) => (
                              <tr key={idx}>
                                <td className="mono">{cf.field}</td>
                                <td>
                                  <strong>{String(cf.requested)}</strong>
                                </td>
                                <td>{String(cf.alias_value)}</td>
                                <td className="mono">{cf.alias_sku}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                )}

                {dec.missing_fields.length > 0 && (
                  <div className="alert alert-info" style={{ marginTop: 14 }}>
                    <div className="alert-body">
                      <InfoIcon className="icon" />
                      <span>
                        <strong>Missing required attributes:</strong>{" "}
                        {dec.missing_fields.map((f) => (
                          <code key={f} className="mono" style={{ marginRight: 6 }}>
                            {f}
                          </code>
                        ))}
                      </span>
                    </div>
                  </div>
                )}

                {dec.clarification_question_fr && (
                  <div style={{ marginTop: 14 }}>
                    <span className="field-label">Buyer clarification question (French)</span>
                    <div className="question-box" style={{ marginTop: 4 }}>
                      <span data-testid="buyer-question-fr">{dec.clarification_question_fr}</span>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() =>
                          void handleCopyQuestion(selectedLine.id, dec.clarification_question_fr!)
                        }
                      >
                        <CopyIcon className="icon" />
                        {copiedId === selectedLine.id ? "Copied" : "Copy"}
                      </button>
                    </div>
                  </div>
                )}

                {dec.route === "PACK_REVIEW" && (
                  <>
                    <hr className="section-divider" />
                    <div
                      className={`action-panel ${
                        selectedLine.consent_status === "ACCEPTED" ? "action-panel-accepted" : ""
                      }`}
                      data-testid="pack-consent-panel"
                    >
                      <div className="card-title">
                        <span>Whole-box pack confirmation</span>
                        <span className={consentBadgeClass(selectedLine.consent_status)}>
                          {selectedLine.consent_status}
                        </span>
                      </div>
                      <p className="muted" style={{ marginTop: 0 }}>
                        Original request is <strong>{formatInt(dec.requested, "pcs")}</strong>.
                        Whole-box rounding proposes{" "}
                        <strong>
                          {dec.boxes} box{dec.boxes === 1 ? "" : "es"} ={" "}
                          {formatInt(dec.proposed, "pcs")} (+{dec.extra} pcs)
                        </strong>{" "}
                        for <strong>{formatEurFromCents(dec.total_cents)} HT</strong>.
                      </p>
                      {selectedLine.consent_status === "INVALIDATED" && (
                        <div className="alert alert-warn">
                          <div className="alert-body">
                            <AlertTriangleIcon className="icon" />
                            <span>
                              Prior consent was invalidated (line or active catalog price/pack
                              changed). Refresh catalog if needed and capture a new confirmation.
                            </span>
                          </div>
                        </div>
                      )}
                      {!isSales ? (
                        <div className="alert alert-info" style={{ marginBottom: 0 }}>
                          <div className="alert-body">
                            <InfoIcon className="icon" />
                            <span>
                              Viewing as <strong>{actor.role}</strong>. Switch to a{" "}
                              <strong>Sales</strong> actor in the top bar to record pack consent.
                            </span>
                          </div>
                        </div>
                      ) : (
                        <>
                          <div className="quick-chips">
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => {
                                setConsentSource("Email confirmation");
                                if (!consentReason.trim()) {
                                  setConsentReason(
                                    `Customer accepted ${dec.proposed} pcs (${dec.boxes} boxes).`,
                                  );
                                }
                              }}
                            >
                              Source: Email confirmation
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => {
                                setConsentSource("Phone confirmation");
                                if (!consentReason.trim()) {
                                  setConsentReason(
                                    `Customer confirmed ${dec.proposed} pcs by phone.`,
                                  );
                                }
                              }}
                            >
                              Source: Phone confirmation
                            </button>
                          </div>
                          <div className="grid-3">
                            <div className="field-group">
                              <label className="field-label" htmlFor="consent-source">
                                Consent source (required)
                              </label>
                              <input
                                id="consent-source"
                                type="text"
                                placeholder="e.g. Customer email 14:20"
                                value={consentSource}
                                onChange={(e) => setConsentSource(e.target.value)}
                              />
                            </div>
                            <div className="field-group">
                              <label className="field-label" htmlFor="consented-qty">
                                Consented quantity (pcs)
                              </label>
                              <input
                                id="consented-qty"
                                type="number"
                                min={1}
                                value={consentedQty}
                                onChange={(e) => setConsentedQty(e.target.value)}
                              />
                            </div>
                            <div className="field-group">
                              <label className="field-label" htmlFor="consent-reason">
                                Reason / note
                              </label>
                              <input
                                id="consent-reason"
                                type="text"
                                placeholder="Customer confirmed 3 boxes"
                                value={consentReason}
                                onChange={(e) => setConsentReason(e.target.value)}
                              />
                            </div>
                          </div>
                          <div className="btn-row">
                            <button
                              type="button"
                              className="btn btn-success"
                              disabled={busy}
                              onClick={() => void handlePackConsent(true)}
                            >
                              <CheckCircleIcon className="icon" />
                              Accept {dec.proposed} pcs
                            </button>
                            <button
                              type="button"
                              className="btn btn-danger"
                              disabled={busy}
                              onClick={() => void handlePackConsent(false)}
                            >
                              Reject Proposal
                            </button>
                          </div>
                        </>
                      )}
                    </div>
                  </>
                )}

                <hr className="section-divider" />

                <form onSubmit={handleSaveReview} data-testid="review-override-form">
                  <div className="card-title">
                    <span>Resolve exception / attribute override</span>
                  </div>
                  {showGradeHelpers && (
                    <div className="quick-chips">
                      <span className="field-hint" style={{ alignSelf: "center" }}>
                        Quick grade fill:
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => {
                          setOvGrade("A2");
                          if (!reviewReason.trim()) {
                            setReviewReason("Customer confirmed stainless grade A2.");
                          }
                        }}
                      >
                        Set grade A2
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => {
                          setOvGrade("A4");
                          if (!reviewReason.trim()) {
                            setReviewReason("Customer confirmed stainless grade A4.");
                          }
                        }}
                      >
                        Set grade A4
                      </button>
                    </div>
                  )}
                  {!isSales ? (
                    <div className="alert alert-info">
                      <div className="alert-body">
                        <InfoIcon className="icon" />
                        <span>
                          Viewing as <strong>{actor.role}</strong>. Switch to a{" "}
                          <strong>Sales</strong> actor to submit attribute overrides or select a
                          manual SKU.
                        </span>
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="grid-3">
                        <div className="field-group">
                          <label className="field-label" htmlFor="ov-head">
                            Head type
                          </label>
                          <select
                            id="ov-head"
                            value={ovHead}
                            onChange={(e) => setOvHead(e.target.value)}
                          >
                            <option value="">Keep extracted</option>
                            <option value="CHC">CHC (Socket cap)</option>
                            <option value="TH">TH (Hex head)</option>
                            <option value="FHC">FHC (Countersunk)</option>
                          </select>
                        </div>
                        <div className="field-group">
                          <label className="field-label" htmlFor="ov-thread">
                            Thread (mm)
                          </label>
                          <input
                            id="ov-thread"
                            type="number"
                            min={1}
                            placeholder="e.g. 6"
                            value={ovThread}
                            onChange={(e) => setOvThread(e.target.value)}
                          />
                        </div>
                        <div className="field-group">
                          <label className="field-label" htmlFor="ov-length">
                            Length (mm)
                          </label>
                          <input
                            id="ov-length"
                            type="number"
                            min={1}
                            placeholder="e.g. 20"
                            value={ovLength}
                            onChange={(e) => setOvLength(e.target.value)}
                          />
                        </div>
                        <div className="field-group">
                          <label className="field-label" htmlFor="ov-grade">
                            Stainless grade
                          </label>
                          <select
                            id="ov-grade"
                            value={ovGrade}
                            onChange={(e) => setOvGrade(e.target.value)}
                          >
                            <option value="">Keep extracted</option>
                            <option value="A2">A2</option>
                            <option value="A4">A4</option>
                          </select>
                        </div>
                        <div className="field-group">
                          <label className="field-label" htmlFor="ov-requested">
                            Requested qty (pcs)
                          </label>
                          <input
                            id="ov-requested"
                            type="number"
                            min={1}
                            placeholder="e.g. 250"
                            value={ovRequested}
                            onChange={(e) => setOvRequested(e.target.value)}
                          />
                        </div>
                        <div className="field-group">
                          <label className="field-label" htmlFor="sku-search">
                            Filter catalog SKU
                          </label>
                          <input
                            id="sku-search"
                            type="text"
                            placeholder="Search SKU or name..."
                            value={skuSearch}
                            onChange={(e) => setSkuSearch(e.target.value)}
                          />
                        </div>
                      </div>

                      <div className="grid-2">
                        <div className="field-group">
                          <label className="field-label" htmlFor="forced-sku">
                            Manual SKU override (optional, one-off only)
                          </label>
                          <select
                            id="forced-sku"
                            value={forcedSku}
                            onChange={(e) => setForcedSku(e.target.value)}
                          >
                            <option value="">None (use rule engine)</option>
                            {filteredProducts.slice(0, 120).map((p) => (
                              <option key={p.sku} value={p.sku}>
                                {p.sku} — {p.name_fr} (pack {p.pack_qty},{" "}
                                {formatEurFromCents(p.price_cents_box)})
                              </option>
                            ))}
                          </select>
                          <span className="field-hint">
                            Applies only to this RFQ line; never modifies shared customer aliases.
                          </span>
                        </div>
                        <div className="field-group">
                          <label className="field-label" htmlFor="review-reason">
                            Reason (required, logged in audit trail)
                          </label>
                          <input
                            id="review-reason"
                            type="text"
                            placeholder="e.g. Customer confirmed stainless A4 by phone"
                            value={reviewReason}
                            onChange={(e) => setReviewReason(e.target.value)}
                          />
                        </div>
                      </div>

                      <button type="submit" className="btn btn-primary" disabled={busy}>
                        {busy ? "Saving..." : "Save Review & Re-evaluate"}
                      </button>
                    </>
                  )}
                </form>

                <hr className="section-divider" />

                <div className="card-title">
                  <span>Extracted fields &amp; provenance</span>
                  <span className="badge badge-slate">{dec.evidence.length} spans</span>
                </div>
                {dec.evidence.length === 0 ? (
                  <p className="muted" style={{ margin: 0 }}>
                    No structured attributes extracted.
                  </p>
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Field</th>
                          <th>Value</th>
                          <th>Source span</th>
                          <th>Method</th>
                        </tr>
                      </thead>
                      <tbody>
                        {dec.evidence.map((ev, idx) => (
                          <tr key={`${ev.field}-${idx}`}>
                            <td className="mono">{ev.field}</td>
                            <td>
                              <strong>{formatEvidenceValue(ev.value)}</strong>
                            </td>
                            <td>{ev.source_text || "—"}</td>
                            <td>
                              <span
                                className={`badge ${
                                  ev.method === "manual_override" ? "badge-amber" : "badge-slate"
                                }`}
                              >
                                {ev.method}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              <div className="card">
                <details className="internal-box" open>
                  <summary>
                    Internal only — Eligible candidates ({dec.candidates.length}), rejected
                    near-matches ({dec.rejected_candidates.length}), and audit log (
                    {lineEvents.length})
                  </summary>

                  <h4 style={{ margin: "14px 0 8px" }}>Ranked eligible candidates</h4>
                  {dec.candidates.length === 0 ? (
                    <p className="muted" style={{ margin: 0 }}>
                      No eligible candidates passed hard attribute constraints.
                    </p>
                  ) : (
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>SKU</th>
                            <th>Designation (FR)</th>
                            <th className="num">Pack</th>
                            <th className="num">Box Price</th>
                            <th className="num">Score</th>
                            <th>Source</th>
                            {isSales && <th>Action</th>}
                          </tr>
                        </thead>
                        <tbody>
                          {dec.candidates.map((cand) => {
                            const isPicked = cand.sku === forcedSku || cand.sku === dec.sku;
                            return (
                              <tr key={cand.sku} className={isPicked ? "row-selected" : ""}>
                                <td className="mono">{cand.sku}</td>
                                <td>{cand.name_fr}</td>
                                <td className="num">{cand.pack_qty}</td>
                                <td className="num">{formatEurFromCents(cand.price_cents_box)}</td>
                                <td className="num">
                                  {cand.score !== null ? cand.score.toFixed(1) : "—"}
                                </td>
                                <td className="mono">{cand.score_source}</td>
                                {isSales && (
                                  <td>
                                    <button
                                      type="button"
                                      className={`btn btn-sm ${cand.sku === forcedSku ? "btn-primary" : ""}`}
                                      onClick={() => setForcedSku(cand.sku)}
                                    >
                                      {cand.sku === forcedSku ? "Selected" : "Use SKU"}
                                    </button>
                                  </td>
                                )}
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}

                  {dec.rejected_candidates.length > 0 && (
                    <>
                      <h4 style={{ margin: "16px 0 8px" }}>
                        Rejected near-matches (excluded by hard constraints)
                      </h4>
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th>SKU</th>
                              <th>Designation (FR)</th>
                              <th>Rejection reasons</th>
                            </tr>
                          </thead>
                          <tbody>
                            {dec.rejected_candidates.map((rej) => (
                              <tr key={rej.sku}>
                                <td className="mono">{rej.sku}</td>
                                <td>{rej.name_fr}</td>
                                <td>{rej.rejection_reasons.join("; ") || "Excluded"}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </>
                  )}

                  {dec.ai_suggestions.length > 0 && (
                    <>
                      <h4 style={{ margin: "16px 0 8px" }}>
                        Unverified AI suggestions (for reviewer inspection only)
                      </h4>
                      <pre className="json-box">{JSON.stringify(dec.ai_suggestions, null, 2)}</pre>
                    </>
                  )}

                  <h4 style={{ margin: "16px 0 8px" }}>Append-only audit trail</h4>
                  {lineEvents.length === 0 ? (
                    <p className="muted" style={{ margin: 0 }}>
                      No review or quote events recorded yet.
                    </p>
                  ) : (
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>Time (UTC)</th>
                            <th>Event</th>
                            <th>Actor</th>
                            <th>Reason / source</th>
                            <th>After</th>
                          </tr>
                        </thead>
                        <tbody>
                          {lineEvents.map((ev) => (
                            <tr key={ev.id}>
                              <td className="mono">{formatTimestamp(ev.created_at)}</td>
                              <td className="mono">{ev.event_type}</td>
                              <td>
                                {ev.actor} <span className="muted">({ev.actor_role})</span>
                              </td>
                              <td>
                                {ev.reason}
                                {ev.consent_source && (
                                  <div className="field-hint">Source: {ev.consent_source}</div>
                                )}
                              </td>
                              <td className="mono">{summarizeJson(ev.after)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </details>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
