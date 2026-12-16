import { useCallback, useEffect, useRef, useState } from "react";
import {
  analyzeRfq,
  ApiError,
  approveQuote,
  createErpExport,
  createQuote,
  downloadQuoteXlsx,
  getQuote,
  getRfq,
  listQuoteErpExports,
  reconcileErpExport,
} from "../api";
import {
  AlertOctagonIcon,
  AlertTriangleIcon,
  CheckCircleIcon,
  DownloadIcon,
  InfoIcon,
  RefreshIcon,
  SendIcon,
  ShieldCheckIcon,
} from "../components/Icons";
import {
  erpBadgeClass,
  formatEurFromCents,
  formatInt,
  formatTimestamp,
  quoteBadgeClass,
} from "../format";
import type {
  DemoActor,
  ErpExportRecord,
  MockSimulateMode,
  QuoteDetail,
  RfqDetail,
} from "../types";

interface QuoteExportPageProps {
  rfqId: number;
  actor: DemoActor;
  erpMode: "mock" | "odoo";
  onNavigateReview: () => void;
}

export function QuoteExportPage({
  rfqId,
  actor,
  erpMode,
  onNavigateReview,
}: QuoteExportPageProps) {
  const [rfq, setRfq] = useState<RfqDetail | null>(null);
  const [selectedQuoteId, setSelectedQuoteId] = useState<number | null>(null);
  const [quote, setQuote] = useState<QuoteDetail | null>(null);
  const [erpExports, setErpExports] = useState<ErpExportRecord[]>([]);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const actorRef = useRef(actor);
  actorRef.current = actor;

  const [quoteNotes, setQuoteNotes] = useState("");
  const [approveReason, setApproveReason] = useState("Verified quantities, consent, and pricing.");

  // ERP export controls
  const [idempotencyKey, setIdempotencyKey] = useState("");
  const [externalRef, setExternalRef] = useState("");
  const [simulateMode, setSimulateMode] = useState<MockSimulateMode>("success");

  const loadRfq = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const detail = await getRfq(rfqId);
      setRfq(detail);
      setSelectedQuoteId((prev) => {
        if (prev && detail.quotes.some((q) => q.id === prev)) return prev;
        return detail.quotes.length > 0 ? detail.quotes[detail.quotes.length - 1].id : null;
      });
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load RFQ.");
    } finally {
      setLoading(false);
    }
  }, [rfqId]);

  const loadQuoteDetails = useCallback(async (qid: number) => {
    try {
      const [qDetail, exportsList] = await Promise.all([
        getQuote(qid),
        listQuoteErpExports(qid, actorRef.current),
      ]);
      setQuote(qDetail);
      setErpExports(exportsList);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load quote details.");
    }
  }, []);

  useEffect(() => {
    void loadRfq();
  }, [loadRfq]);

  useEffect(() => {
    if (selectedQuoteId !== null) {
      void loadQuoteDetails(selectedQuoteId);
    } else {
      setQuote(null);
      setErpExports([]);
    }
  }, [selectedQuoteId, loadQuoteDetails]);

  useEffect(() => {
    if (quote) {
      setIdempotencyKey(`quote-${quote.quote_number}`);
      setExternalRef(quote.quote_number);
    }
  }, [quote?.id, quote?.quote_number]);

  const handleCreateQuote = async () => {
    if (!rfq) return;
    setBusy(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const created = await createQuote(
        rfq.id,
        { expected_version: rfq.version, notes: quoteNotes.trim() || null },
        actor,
      );
      setQuoteNotes("");
      await loadRfq();
      if (selectedQuoteId === created.id) {
        await loadQuoteDetails(created.id);
      } else {
        setSelectedQuoteId(created.id);
      }
      setSuccessMsg(`Created immutable quote snapshot ${created.quote_number} (PENDING_APPROVAL).`);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to create quote snapshot.");
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async () => {
    if (!rfq || !quote) return;
    setBusy(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const updated = await approveQuote(
        quote.id,
        {
          expected_version: rfq.version,
          reason: approveReason.trim() || "Approved for export.",
        },
        actor,
      );
      setQuote(updated);
      await loadRfq();
      setSuccessMsg(`Quote ${updated.quote_number} approved by ${actor.id}.`);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to approve quote.");
    } finally {
      setBusy(false);
    }
  };

  const handleDownloadXlsx = async () => {
    if (!quote) return;
    setBusy(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      await downloadQuoteXlsx(quote.id, actor);
      setSuccessMsg(`Downloaded ${quote.quote_number}.xlsx.`);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Excel export failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleRefreshCatalog = async () => {
    if (!rfq) return;
    setBusy(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      await analyzeRfq(rfq.id, { refresh_catalog: true });
      await loadRfq();
      if (selectedQuoteId !== null) {
        await loadQuoteDetails(selectedQuoteId);
      }
      setSuccessMsg("Catalog refreshed on RFQ. Review any invalidated pack consents before re-quoting.");
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to refresh catalog.");
    } finally {
      setBusy(false);
    }
  };

  const handleErpExport = async () => {
    if (!quote) return;
    setBusy(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const res = await createErpExport(
        quote.id,
        {
          idempotency_key: idempotencyKey.trim() || undefined,
          external_reference: externalRef.trim() || undefined,
          simulate: erpMode === "mock" ? simulateMode : undefined,
        },
        actor,
      );
      await loadQuoteDetails(quote.id);
      if (res.replayed) {
        setSuccessMsg(
          `Idempotent replay: returned existing ERP draft ${res.remote_id} (no duplicate written).`,
        );
      } else {
        setSuccessMsg(
          `Created and verified ERP draft ${res.remote_id} (state: ${res.remote_state}, box UoM confirmed).`,
        );
      }
    } catch (err: unknown) {
      if (quote) {
        try {
          setErpExports(await listQuoteErpExports(quote.id, actor));
        } catch {
          // Ignore refresh error.
        }
      }
      if (err instanceof ApiError) {
        setErrorMsg(`[${err.code || `HTTP ${err.status}`}] ${err.message}`);
      } else {
        setErrorMsg("ERP export failed.");
      }
    } finally {
      setBusy(false);
    }
  };

  const handleReconcile = async (exportId: number) => {
    if (!quote) return;
    setBusy(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const res = await reconcileErpExport(exportId, actor);
      await loadQuoteDetails(quote.id);
      if (res.status === "SUCCEEDED") {
        setSuccessMsg(
          `Reconciled export #${exportId}: confirmed existing remote draft ${res.remote_id}.`,
        );
      } else {
        setSuccessMsg(
          `Reconciled export #${exportId}: marked ${res.status} (${res.error_code || "no remote draft found"}).`,
        );
      }
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Reconciliation failed.");
    } finally {
      setBusy(false);
    }
  };

  if (loading && !rfq) {
    return <div className="card">Loading quote workspace for RFQ #{rfqId}...</div>;
  }

  if (!rfq) {
    return (
      <div className="card">
        <div className="alert alert-error">
          <div className="alert-body">
            <AlertOctagonIcon className="icon" />
            <span>{errorMsg || `RFQ #${rfqId} not found.`}</span>
          </div>
        </div>
      </div>
    );
  }

  const canApprove =
    quote !== null &&
    quote.status === "PENDING_APPROVAL" &&
    actor.role === "approver" &&
    actor.id !== quote.created_by &&
    quote.rfq_version === rfq.version &&
    quote.catalog_drift.length === 0;

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">
            Quote &amp; Export · RFQ #{rfq.id} ({rfq.customer})
          </h1>
          <p className="page-subtitle">
            RFQ version <strong className="mono">v{rfq.version}</strong> · Active catalog{" "}
            <strong className="mono">{rfq.catalog_version}</strong> · All amounts in EUR excluding
            tax (HT).
          </p>
        </div>
        <div className="btn-row">
          <button type="button" className="btn btn-sm" onClick={onNavigateReview}>
            Back to Line Review
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void loadRfq()}
            disabled={busy}
          >
            <RefreshIcon className="icon" />
            Reload
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="alert alert-error" role="alert" data-testid="quote-error">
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
        <div className="alert alert-success" role="status" data-testid="quote-success">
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

      <div className="card">
        <div className="card-title">
          <span>Create immutable quote snapshot</span>
          <span className={`badge ${rfq.ready_for_quote ? "badge-emerald" : "badge-amber"}`}>
            {rfq.ready_for_quote ? "READY" : `${rfq.blocked_lines_count} BLOCKED`}
          </span>
        </div>
        {!rfq.ready_for_quote ? (
          <div className="alert alert-warn" style={{ marginBottom: 0 }}>
            <div className="alert-body">
              <AlertTriangleIcon className="icon" />
              <span>
                Quote creation is blocked because {rfq.blocked_lines_count} line
                {rfq.blocked_lines_count === 1 ? "" : "s"}{" "}
                {rfq.blocked_lines_count === 1 ? "is" : "are"} still unresolved or awaiting
                whole-box consent.
              </span>
            </div>
            <button type="button" className="btn btn-sm" onClick={onNavigateReview}>
              Resolve in Line Review
            </button>
          </div>
        ) : (
          <>
            <div className="field-group">
              <label className="field-label" htmlFor="quote-notes">
                Internal quote note (optional — strictly excluded from Excel exports)
              </label>
              <input
                id="quote-notes"
                type="text"
                placeholder="Internal approval context only"
                value={quoteNotes}
                onChange={(e) => setQuoteNotes(e.target.value)}
                disabled={actor.role !== "sales"}
              />
            </div>
            <div className="btn-row">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy || actor.role !== "sales"}
                onClick={() => void handleCreateQuote()}
              >
                Create Quote Snapshot (from RFQ v{rfq.version})
              </button>
              {actor.role !== "sales" && (
                <span className="field-hint">
                  Switch to a <strong>Sales</strong> role to create a quote snapshot.
                </span>
              )}
            </div>
          </>
        )}
      </div>

      {rfq.quotes.length > 0 && (
        <div className="card">
          <div className="card-title">
            <span>Quote versions ({rfq.quotes.length})</span>
          </div>
          <div className="btn-row">
            {rfq.quotes.map((q) => (
              <button
                key={q.id}
                type="button"
                className={`quote-tab ${q.id === selectedQuoteId ? "active" : ""}`}
                onClick={() => setSelectedQuoteId(q.id)}
              >
                <div className="line-item-top">
                  <strong className="mono">{q.quote_number}</strong>
                  <span className={quoteBadgeClass(q.status)}>{q.status}</span>
                </div>
                <div className="field-hint">
                  RFQ v{q.rfq_version} · {q.catalog_version_code} ·{" "}
                  <strong>{formatEurFromCents(q.total_cents)}</strong>
                </div>
              </button>
            ))}
          </div>
        </div>
      )}

      {quote && (
        <>
          <div className="card" data-testid="quote-detail-card">
            <div className="card-title">
              <span>
                <span className="mono">{quote.quote_number}</span> · {quote.customer_display_name}
              </span>
              <span className={quoteBadgeClass(quote.status)} data-testid="quote-status-badge">
                {quote.status}
              </span>
            </div>

            <div className="quote-stepper">
              <div className="stepper-node done">
                <span className="stepper-badge">1</span>
                <div>
                  <div className="stepper-title">Snapshot Created</div>
                  <div className="stepper-sub">
                    by {quote.created_by} (RFQ v{quote.rfq_version})
                  </div>
                </div>
              </div>
              <div
                className={`stepper-node ${
                  quote.status === "APPROVED"
                    ? "done"
                    : quote.status === "PENDING_APPROVAL"
                      ? "current"
                      : ""
                }`}
              >
                <span className="stepper-badge">2</span>
                <div>
                  <div className="stepper-title">Approver Sign-off</div>
                  <div className="stepper-sub">
                    {quote.approved_by ? `Approved by ${quote.approved_by}` : "Separate approver required"}
                  </div>
                </div>
              </div>
              <div className={`stepper-node ${quote.can_export ? "done" : ""}`}>
                <span className="stepper-badge">3</span>
                <div>
                  <div className="stepper-title">XLSX &amp; ERP Export</div>
                  <div className="stepper-sub">
                    {quote.can_export ? "Unlocked & price-verified" : "Locked until approved & current"}
                  </div>
                </div>
              </div>
            </div>

            <div className="grid-metrics" style={{ marginBottom: 14 }}>
              <div className="metric-tile">
                <div className="metric-label">Catalog snapshot</div>
                <div className="metric-value mono">{quote.catalog_version_code}</div>
              </div>
              <div className="metric-tile">
                <div className="metric-label">RFQ version</div>
                <div className="metric-value mono">v{quote.rfq_version}</div>
              </div>
              <div className="metric-tile">
                <div className="metric-label">Created by</div>
                <div className="metric-value">{quote.created_by}</div>
              </div>
              <div className="metric-tile">
                <div className="metric-label">Approved by</div>
                <div className="metric-value">{quote.approved_by || "Pending"}</div>
              </div>
              <div className="metric-tile">
                <div className="metric-label">Total boxes</div>
                <div className="metric-value" data-testid="quote-total-boxes">
                  {formatInt(quote.total_boxes)}
                </div>
              </div>
              <div className="metric-tile">
                <div className="metric-label">Total pieces</div>
                <div className="metric-value" data-testid="quote-total-pieces">
                  {formatInt(quote.total_pieces, "pcs")}
                </div>
              </div>
              <div className="metric-tile metric-tile--accent">
                <div className="metric-label">Total (HT)</div>
                <div className="metric-value" data-testid="quote-total-eur">
                  {formatEurFromCents(quote.total_cents)}
                </div>
              </div>
            </div>

            {quote.catalog_drift.length > 0 && (
              <div className="alert alert-error" data-testid="catalog-drift-banner">
                <div className="alert-body">
                  <AlertOctagonIcon className="icon" />
                  <div>
                    <strong>Active catalog drift detected:</strong> Export and approval are blocked
                    while prices or pack sizes differ from this snapshot.
                    <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                      {quote.catalog_drift.map((d, idx) => (
                        <li key={idx}>
                          Line #{d.line_no} (<code className="mono">{d.sku}</code>) {d.field}:
                          snapshot <strong>{String(d.snapshot_value)}</strong> vs active (
                          {d.active_catalog_version}) <strong>{String(d.active_value)}</strong>
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy}
                  onClick={() => void handleRefreshCatalog()}
                >
                  Refresh Catalog
                </button>
              </div>
            )}

            {quote.export_block_reason && quote.catalog_drift.length === 0 && (
              <div className="alert alert-info">
                <div className="alert-body">
                  <InfoIcon className="icon" />
                  <span>
                    <strong>Export guard:</strong> {quote.export_block_reason}
                  </span>
                </div>
              </div>
            )}

            <p className="field-hint" style={{ marginTop: 0 }}>
              Customer-facing French quote preview below. Each source line is kept separate (same
              SKUs are never merged).
            </p>
            <div className="table-wrap">
              <table data-testid="quote-lines-table">
                <thead>
                  <tr>
                    <th>Référence</th>
                    <th>Désignation</th>
                    <th className="num">Conditionnement</th>
                    <th className="num">Nb de boîtes</th>
                    <th className="num">Quantité livrée</th>
                    <th className="num">Prix HT / boîte</th>
                    <th className="num">Total HT</th>
                  </tr>
                </thead>
                <tbody>
                  {quote.lines.map((ln) => (
                    <tr key={ln.id}>
                      <td className="mono">{ln.sku}</td>
                      <td>{ln.name_fr}</td>
                      <td className="num">{formatInt(ln.pack_qty)}</td>
                      <td className="num">{formatInt(ln.boxes)}</td>
                      <td className="num">{formatInt(ln.delivered_qty)}</td>
                      <td className="num">{formatEurFromCents(ln.price_cents_box)}</td>
                      <td className="num">{formatEurFromCents(ln.total_cents)}</td>
                    </tr>
                  ))}
                  <tr className="totals-row">
                    <td>Total général</td>
                    <td>{quote.currency} HT</td>
                    <td />
                    <td className="num">{formatInt(quote.total_boxes)}</td>
                    <td className="num">{formatInt(quote.total_pieces)}</td>
                    <td />
                    <td className="num">{formatEurFromCents(quote.total_cents)}</td>
                  </tr>
                </tbody>
              </table>
            </div>

            <hr className="section-divider" />

            <div className="grid-2">
              <div className="sub-panel">
                <h4 style={{ margin: "0 0 8px", display: "flex", alignItems: "center", gap: 6 }}>
                  <ShieldCheckIcon className="icon" />
                  Approval (separation of duties)
                </h4>
                {quote.status === "APPROVED" ? (
                  <div className="alert alert-success" style={{ marginBottom: 0 }}>
                    <div className="alert-body">
                      <CheckCircleIcon className="icon" />
                      <span>
                        Approved by <strong>{quote.approved_by}</strong> on{" "}
                        {formatTimestamp(quote.approved_at)}.
                      </span>
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="field-group">
                      <label className="field-label" htmlFor="approve-reason">
                        Approval reason
                      </label>
                      <input
                        id="approve-reason"
                        type="text"
                        value={approveReason}
                        onChange={(e) => setApproveReason(e.target.value)}
                      />
                    </div>
                    <button
                      type="button"
                      className="btn btn-success"
                      disabled={busy || !canApprove}
                      onClick={() => void handleApprove()}
                    >
                      <ShieldCheckIcon className="icon" />
                      Approve Quote
                    </button>
                    {!canApprove && quote.status === "PENDING_APPROVAL" && (
                      <p className="field-hint" style={{ marginTop: 8, marginBottom: 0 }}>
                        {actor.role !== "approver"
                          ? "Switch to Approver · bob.approver in the top bar to approve."
                          : actor.id === quote.created_by
                            ? "Self-approval is forbidden. Use a different approver account."
                            : "Resolve RFQ version or catalog drift before approving."}
                      </p>
                    )}
                  </>
                )}
              </div>

              <div className="sub-panel">
                <h4 style={{ margin: "0 0 8px", display: "flex", alignItems: "center", gap: 6 }}>
                  <DownloadIcon className="icon" />
                  Customer Excel export
                </h4>
                <p className="field-hint" style={{ marginTop: 0 }}>
                  Generates sheet <code className="mono">Devis</code> with exact EUR totals,
                  escaped text cells (no formula injection), and zero internal notes.
                </p>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busy || !quote.can_export}
                  onClick={() => void handleDownloadXlsx()}
                >
                  <DownloadIcon className="icon" />
                  Download Excel (.xlsx)
                </button>
              </div>
            </div>
          </div>

          <div className="card" data-testid="erp-export-card">
            <div className="card-title">
              <span>ERP Draft Export</span>
              <span className="badge badge-slate">
                {erpMode === "mock" ? "Mock ERP adapter" : "Odoo 19 (JSON-2)"}
              </span>
            </div>
            <p className="field-hint" style={{ marginTop: 0 }}>
              Every line is transmitted in <strong>boxes</strong> with per-box pricing (never raw
              pieces against a box price) and verified by read-back before marking{" "}
              <code className="mono">SUCCEEDED</code>.
            </p>

            <div className="grid-3">
              <div className="field-group">
                <label className="field-label" htmlFor="erp-idem-key">
                  Idempotency key
                </label>
                <input
                  id="erp-idem-key"
                  type="text"
                  value={idempotencyKey}
                  onChange={(e) => setIdempotencyKey(e.target.value)}
                />
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="erp-ext-ref">
                  External reference (part of payload hash)
                </label>
                <input
                  id="erp-ext-ref"
                  type="text"
                  value={externalRef}
                  onChange={(e) => setExternalRef(e.target.value)}
                />
              </div>
              {erpMode === "mock" && (
                <div className="field-group">
                  <label className="field-label" htmlFor="erp-sim-mode">
                    Mock simulation scenario
                  </label>
                  <select
                    id="erp-sim-mode"
                    value={simulateMode}
                    onChange={(e) => setSimulateMode(e.target.value as MockSimulateMode)}
                  >
                    <option value="success">Normal (create &amp; verify draft)</option>
                    <option value="lost_response">
                      Lost response after remote write (UNKNOWN)
                    </option>
                    <option value="lost_before_write">
                      Timeout before remote write (UNKNOWN)
                    </option>
                    <option value="reject">Deterministic remote rejection (FAILED)</option>
                    <option value="unit_piece_only">
                      ERP unit piece-only mismatch (blocked)
                    </option>
                  </select>
                </div>
              )}
            </div>

            <div className="btn-row" style={{ marginBottom: 14 }}>
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy || !quote.can_export}
                onClick={() => void handleErpExport()}
              >
                <SendIcon className="icon" />
                Create ERP Draft
              </button>
              <span className="field-hint">
                Re-sending with the same key and payload replays the existing draft ID. Changing the
                external reference with the same key returns HTTP 409.
              </span>
            </div>

            <h4 style={{ margin: "10px 0 8px" }}>Export ledger ({erpExports.length})</h4>
            {erpExports.length === 0 ? (
              <div className="sub-panel">
                <p className="muted" style={{ margin: 0 }}>
                  No ERP export attempts recorded for this quote yet.
                </p>
              </div>
            ) : (
              <div className="table-wrap">
                <table data-testid="erp-ledger-table">
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>Status</th>
                      <th>Idempotency Key</th>
                      <th>Remote ID</th>
                      <th>Payload Hash</th>
                      <th>Error / Notes</th>
                      <th>Updated</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {erpExports.map((exp) => (
                      <tr key={exp.id}>
                        <td className="mono">#{exp.id}</td>
                        <td>
                          <span className={erpBadgeClass(exp.status)}>{exp.status}</span>
                        </td>
                        <td className="mono">{exp.idempotency_key}</td>
                        <td className="mono">{exp.remote_id || "—"}</td>
                        <td className="mono" title={exp.payload_hash}>
                          {exp.payload_hash.slice(0, 12)}…
                        </td>
                        <td>
                          {exp.error_code ? (
                            <span>
                              <strong className="mono">{exp.error_code}</strong>:{" "}
                              {exp.error_message}
                            </span>
                          ) : exp.remote_state ? (
                            <span className="muted">Verified ({exp.remote_state})</span>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="mono">{formatTimestamp(exp.updated_at)}</td>
                        <td>
                          {exp.status === "UNKNOWN" ? (
                            <button
                              type="button"
                              className="btn btn-sm btn-primary"
                              disabled={busy}
                              onClick={() => void handleReconcile(exp.id)}
                            >
                              <RefreshIcon className="icon" />
                              Reconcile
                            </button>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {erpExports.some((e) => e.remote_snapshot) && (
              <details className="internal-box" style={{ marginTop: 14 }}>
                <summary>Latest read-back verification snapshot (remote draft)</summary>
                <pre className="json-box">
                  {JSON.stringify(
                    erpExports.find((e) => e.remote_snapshot)?.remote_snapshot,
                    null,
                    2,
                  )}
                </pre>
              </details>
            )}
          </div>
        </>
      )}
    </div>
  );
}
