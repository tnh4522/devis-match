import { useEffect, useState } from "react";
import {
  analyzeRfq,
  ApiError,
  createRfq,
  getRfqTemplateUrl,
  importRfqXlsx,
  listCustomers,
  listModels,
  listRfqs,
  previewRfqXlsx,
} from "../api";
import {
  AlertOctagonIcon,
  ArrowRightIcon,
  CheckCircleIcon,
  DownloadIcon,
  FileSpreadsheetIcon,
  RefreshIcon,
  UploadCloudIcon,
} from "../components/Icons";
import { formatTimestamp } from "../format";
import type {
  Customer,
  LocalModelInfo,
  RfqListItem,
  ValidationRowError,
  XlsxPreviewResponse,
} from "../types";

interface NewRequestPageProps {
  onOpenRfq: (rfqId: number) => void;
}

const PRESETS: Array<{ label: string; hint: string; customerId: string; text: string }> = [
  {
    label: "V-17 (Nord pack review)",
    hint: "Atelier Nord · PACK_REVIEW · 36.00 EUR",
    customerId: "cust_atelier_nord",
    text: "Bonjour, merci de chiffrer 250 vis réf. V-17.",
  },
  {
    label: "V-17 (Sud exact draft)",
    hint: "Atelier Sud · DRAFT · 45.00 EUR",
    customerId: "cust_atelier_sud",
    text: "Bonjour, merci de chiffrer 250 vis réf. V-17.",
  },
  {
    label: "V-17 + A4 (Nord conflict)",
    hint: "Atelier Nord · CONFLICT (A4 vs A2)",
    customerId: "cust_atelier_nord",
    text: "Devis pour 250 vis réf. V-17 en inox A4, svp.",
  },
  {
    label: "Nord 2-line quote (60 EUR)",
    hint: "2 lines · 5 boxes · 500 pcs · 60.00 EUR",
    customerId: "cust_atelier_nord",
    text: [
      "Bonjour, merci de chiffrer 250 vis réf. V-17.",
      "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.",
    ].join("\n"),
  },
  {
    label: "4-line mixed RFQ (1 blocked)",
    hint: "4 lines · missing grade stops quote",
    customerId: "cust_atelier_nord",
    text: [
      "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.",
      "Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?",
      "Merci de chiffrer 200 vis CHC M4x12 A4.",
      "Merci de chiffrer 100 vis TH M6x20 inox A2.",
    ].join("\n"),
  },
  {
    label: "Raw messy French email (AI)",
    hint: "Smart email filter + BTR / 316L / negation",
    customerId: "cust_atelier_sud",
    text: [
      "Objet : Demande de prix urgente - Chantier Lyon 69003",
      "Bonjour,",
      "Merci de nous chiffrer pour livraison avant le 15/05/2026 :",
      "- 100 vis BTR M6x20 en 316L (pas de A2 svp)",
      "- 200 pcs vis a tete cylindriqe 6 pans creux M6x20 inox A2",
      "Cordialement, Jean Dupont | Tél : 06 12 34 56 78",
    ].join("\n"),
  },
];

function splitPreviewLines(raw: string): string[] {
  return raw
    .split(/\r\n|\r|\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0);
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

export function NewRequestPage({ onOpenRfq }: NewRequestPageProps) {
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [recentRfqs, setRecentRfqs] = useState<RfqListItem[]>([]);
  const [refreshingRecent, setRefreshingRecent] = useState(false);
  const [customerId, setCustomerId] = useState<string>("");
  const [mode, setMode] = useState<"text" | "xlsx">("text");
  const [rawText, setRawText] = useState<string>("");
  const [notes, setNotes] = useState<string>("");
  const [smartEmail, setSmartEmail] = useState<boolean>(false);
  const [availableModels, setAvailableModels] = useState<LocalModelInfo[]>([]);
  const [selectedConfig, setSelectedConfig] = useState<string>("");

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [xlsxPreview, setXlsxPreview] = useState<XlsxPreviewResponse | null>(null);
  const [xlsxBusy, setXlsxBusy] = useState(false);

  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [rowErrors, setRowErrors] = useState<ValidationRowError[]>([]);

  const fetchRecent = () => {
    setRefreshingRecent(true);
    listRfqs()
      .then(setRecentRfqs)
      .catch(() => setRecentRfqs([]))
      .finally(() => setRefreshingRecent(false));
  };

  useEffect(() => {
    listCustomers()
      .then((list) => {
        setCustomers(list);
        if (list.length > 0) {
          setCustomerId((prev) => prev || list[0].id);
        }
      })
      .catch((err: unknown) => {
        setErrorMsg(err instanceof Error ? err.message : "Failed to load customers.");
      });
    listModels()
      .then((res) => setAvailableModels(res.models.filter((item) => item.available)))
      .catch(() => setAvailableModels([]));
    fetchRecent();
  }, []);

  const previewLines = splitPreviewLines(rawText);

  const handleUpdatePreviewLine = (index: number, nextValue: string) => {
    const next = [...previewLines];
    next[index] = nextValue;
    setRawText(next.join("\n"));
  };

  const handleFileSelected = async (file: File | null) => {
    setSelectedFile(file);
    setXlsxPreview(null);
    setErrorMsg(null);
    setRowErrors([]);
    if (!file || !customerId) return;

    setXlsxBusy(true);
    try {
      const preview = await previewRfqXlsx(customerId, file);
      setXlsxPreview(preview);
    } catch (err: unknown) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
        setRowErrors(err.errors ?? []);
      } else {
        setErrorMsg("Unable to validate the uploaded XLSX file.");
      }
    } finally {
      setXlsxBusy(false);
    }
  };

  const handleDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files?.[0] ?? null;
    if (file) {
      void handleFileSelected(file);
    }
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    setRowErrors([]);
    if (!customerId) {
      setErrorMsg("Please select a customer before analyzing.");
      return;
    }

    setSubmitting(true);
    try {
      let createdId: number;
      if (mode === "text") {
        if (previewLines.length === 0) {
          setErrorMsg("Paste at least one French request line.");
          setSubmitting(false);
          return;
        }
        const rfq = await createRfq(
          smartEmail
            ? {
                customer_id: customerId,
                raw_text: rawText,
                source: "text",
                notes: notes.trim() ? notes.trim() : null,
                smart_email_parsing: true,
              }
            : {
                customer_id: customerId,
                lines: previewLines,
                source: "text",
                notes: notes.trim() ? notes.trim() : null,
              },
        );
        createdId = rfq.id;
      } else {
        if (!selectedFile) {
          setErrorMsg("Select an .xlsx file matching the template first.");
          setSubmitting(false);
          return;
        }
        const rfq = await importRfqXlsx(customerId, selectedFile, notes);
        createdId = rfq.id;
      }

      await analyzeRfq(createdId, selectedConfig ? { config_name: selectedConfig } : {});
      onOpenRfq(createdId);
    } catch (err: unknown) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
        setRowErrors(err.errors ?? []);
      } else {
        setErrorMsg("Unexpected error while submitting the request.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const readyLinesCount = mode === "text" ? previewLines.length : (xlsxPreview?.lines_count ?? 0);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">New Request (Intake)</h1>
          <p className="page-subtitle">
            Scope each request to one buyer, paste French email lines or upload the two-column XLSX
            template, review the split, and run deterministic matching.
          </p>
        </div>
      </div>

      <div className="grid-intake">
        <form className="card" onSubmit={handleSubmit}>
          <div className="card-title">
            <span>Request Intake</span>
            <div className="segmented" role="tablist" aria-label="Input mode">
              <button
                type="button"
                role="tab"
                aria-selected={mode === "text"}
                className={mode === "text" ? "active" : ""}
                onClick={() => {
                  setMode("text");
                  setErrorMsg(null);
                  setRowErrors([]);
                }}
              >
                Paste French Text
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mode === "xlsx"}
                className={mode === "xlsx" ? "active" : ""}
                onClick={() => {
                  setMode("xlsx");
                  setErrorMsg(null);
                  setRowErrors([]);
                }}
              >
                <FileSpreadsheetIcon className="icon" />
                Upload XLSX Template
              </button>
            </div>
          </div>

          <div className="field-group">
            <label className="field-label" htmlFor="customer-select">
              Customer (required)
            </label>
            <select
              id="customer-select"
              value={customerId}
              onChange={(e) => setCustomerId(e.target.value)}
              required
            >
              {customers.length === 0 && <option value="">Loading customers...</option>}
              {customers.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.display_name} ({c.id})
                </option>
              ))}
            </select>
            <span className="field-hint">
              Customer-specific references (such as <code className="mono">V-17</code>) are
              strictly scoped to the selected buyer and never leak across accounts.
            </span>
          </div>

          {errorMsg && (
            <div className="alert alert-error" role="alert" data-testid="intake-error">
              <div className="alert-body">
                <AlertOctagonIcon className="icon" />
                <div style={{ flex: 1 }}>
                  <strong>Validation or submission error:</strong> {errorMsg}
                  {rowErrors.length > 0 && (
                    <div className="table-wrap" style={{ marginTop: 8 }}>
                      <table>
                        <thead>
                          <tr>
                            <th>Row / Line</th>
                            <th>Column / Token</th>
                            <th>Details</th>
                          </tr>
                        </thead>
                        <tbody>
                          {rowErrors.map((err, idx) => (
                            <tr key={idx}>
                              <td className="mono">
                                {err.row !== undefined && err.row !== null
                                  ? `Row ${err.row}`
                                  : err.line_no !== undefined && err.line_no !== null
                                    ? `Line ${err.line_no}`
                                    : "File"}
                              </td>
                              <td className="mono">{err.column || err.source_text || "—"}</td>
                              <td>{err.message || err.reason || "Invalid value"}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </div>
              <button
                type="button"
                className="alert-close"
                aria-label="Dismiss error"
                onClick={() => {
                  setErrorMsg(null);
                  setRowErrors([]);
                }}
              >
                ×
              </button>
            </div>
          )}

          {mode === "text" ? (
            <>
              <div className="field-group">
                <div className="btn-row" style={{ justifyContent: "space-between" }}>
                  <span className="field-label">Quick demo scenarios (synthetic)</span>
                  {rawText && (
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      onClick={() => {
                        setRawText("");
                        setErrorMsg(null);
                      }}
                    >
                      Clear text
                    </button>
                  )}
                </div>
                <div className="preset-grid">
                  {PRESETS.map((preset) => {
                    const isActive =
                      customerId === preset.customerId && rawText.trim() === preset.text.trim();
                    return (
                      <button
                        key={preset.label}
                        type="button"
                        aria-label={preset.label}
                        className={`preset-chip ${isActive ? "active" : ""}`}
                        onClick={() => {
                          setCustomerId(preset.customerId);
                          setRawText(preset.text);
                          setSmartEmail(preset.label.toLowerCase().includes("email"));
                          setErrorMsg(null);
                          setRowErrors([]);
                        }}
                      >
                        <span className="preset-chip-title">{preset.label}</span>
                        <span className="preset-chip-meta">{preset.hint}</span>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="rfq-raw-text">
                  French request text (one item per line, max 50 lines)
                </label>
                <textarea
                  id="rfq-raw-text"
                  placeholder="Bonjour, merci de chiffrer 250 vis réf. V-17."
                  value={rawText}
                  onChange={(e) => setRawText(e.target.value)}
                />
                <span className="field-hint">
                  Blank lines are ignored. Difficult or incomplete lines stay verbatim and are
                  flagged during review instead of being silently dropped.
                </span>
              </div>

              <div className="ai-options-row">
                <label className="checkbox-inline">
                  <input
                    type="checkbox"
                    checked={smartEmail}
                    onChange={(e) => setSmartEmail(e.target.checked)}
                  />
                  <span>
                    Smart Email Parsing (Stage 1 AI filters greetings, headers &amp; signatures)
                  </span>
                </label>
                {availableModels.length > 0 && (
                  <div className="btn-row" style={{ gap: 8 }}>
                    <label className="field-label" htmlFor="model-config-select" style={{ margin: 0 }}>
                      Extractor model
                    </label>
                    <select
                      id="model-config-select"
                      className="select-input"
                      value={selectedConfig}
                      onChange={(e) => setSelectedConfig(e.target.value)}
                    >
                      <option value="">Default (server config)</option>
                      {availableModels.map((m) => (
                        <option key={m.config_name} value={m.config_name}>
                          {m.config_name} ({m.model_family})
                        </option>
                      ))}
                    </select>
                  </div>
                )}
              </div>

              {previewLines.length > 0 && (
                <div className="field-group">
                  <span className="field-label">
                    Line-split preview ({previewLines.length} line
                    {previewLines.length === 1 ? "" : "s"})
                  </span>
                  <div className="table-wrap">
                    <table data-testid="text-preview-table">
                      <thead>
                        <tr>
                          <th style={{ width: 72 }}>Line #</th>
                          <th>Verbatim French text (editable before analysis)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {previewLines.map((line, idx) => (
                          <tr key={idx}>
                            <td className="mono">{idx + 1}</td>
                            <td>
                              <input
                                type="text"
                                aria-label={`Preview line ${idx + 1}`}
                                value={line}
                                onChange={(e) => handleUpdatePreviewLine(idx, e.target.value)}
                                style={{ width: "100%" }}
                              />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </>
          ) : (
            <div className="field-group">
              <div className="btn-row" style={{ marginBottom: 10 }}>
                <a className="btn btn-sm" href={getRfqTemplateUrl()} download>
                  <DownloadIcon className="icon" />
                  Download XLSX Template
                </a>
                <span className="field-hint">
                  Exact headers: <code className="mono">line_no</code>,{" "}
                  <code className="mono">request_fr</code> · Max 1 MB · Max 50 rows · Formula cells
                  rejected.
                </span>
              </div>

              <div
                className={`dropzone ${dragging ? "dragging" : ""}`}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragging(true);
                }}
                onDragLeave={() => setDragging(false)}
                onDrop={handleDrop}
              >
                <UploadCloudIcon className="icon-lg" style={{ color: "var(--navy)" }} />
                <div className="dropzone-title">
                  {selectedFile
                    ? `${selectedFile.name} (${formatFileSize(selectedFile.size)})`
                    : "Drop your .xlsx workbook here or choose a file"}
                </div>
                <div className="dropzone-sub">
                  Validates headers, duplicate line numbers, and formula cells before import.
                </div>
                <input
                  id="rfq-xlsx-input"
                  aria-label="Select .xlsx file"
                  type="file"
                  accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                  onChange={(e) => {
                    const file = e.target.files?.[0] ?? null;
                    void handleFileSelected(file);
                  }}
                />
              </div>

              {xlsxBusy && (
                <span className="field-hint" style={{ marginTop: 6 }}>
                  Validating workbook structure and checking for formula cells...
                </span>
              )}
              {xlsxPreview && (
                <div style={{ marginTop: 12 }}>
                  <div className="alert alert-success">
                    <div className="alert-body">
                      <CheckCircleIcon className="icon" />
                      <span>
                        Validated <strong>{xlsxPreview.filename}</strong> ({xlsxPreview.lines_count}{" "}
                        line{xlsxPreview.lines_count === 1 ? "" : "s"}, original line numbers
                        preserved).
                      </span>
                    </div>
                  </div>
                  <div className="table-wrap">
                    <table data-testid="xlsx-preview-table">
                      <thead>
                        <tr>
                          <th style={{ width: 95 }}>Excel Row</th>
                          <th style={{ width: 85 }}>line_no</th>
                          <th>request_fr</th>
                        </tr>
                      </thead>
                      <tbody>
                        {xlsxPreview.lines.map((ln) => (
                          <tr key={ln.line_no}>
                            <td className="mono">{ln.excel_row}</td>
                            <td className="mono">{ln.line_no}</td>
                            <td>{ln.request_fr}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}

          <div className="field-group">
            <label className="field-label" htmlFor="rfq-notes">
              Internal RFQ notes (optional — greetings, delivery terms, never exported)
            </label>
            <input
              id="rfq-notes"
              type="text"
              placeholder="Internal context only; excluded from Excel quote exports"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
            />
          </div>

          <div className="cta-bar">
            <span className="field-hint">
              {readyLinesCount > 0
                ? `${readyLinesCount} line${readyLinesCount === 1 ? "" : "s"} staged for matching.`
                : "Stage at least 1 line above to run matching."}
            </span>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={
                submitting ||
                !customerId ||
                (mode === "text" ? previewLines.length === 0 : !xlsxPreview || xlsxBusy)
              }
            >
              {submitting ? "Analyzing..." : "Analyze Request"}
              <ArrowRightIcon className="icon" />
            </button>
          </div>
        </form>

        <aside className="card">
          <div className="card-title">
            <span>Recent Requests</span>
            <div className="btn-row">
              <span className="badge badge-slate">{recentRfqs.length}</span>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                aria-label="Refresh recent requests"
                disabled={refreshingRecent}
                onClick={fetchRecent}
              >
                <RefreshIcon className="icon" />
              </button>
            </div>
          </div>
          {recentRfqs.length === 0 ? (
            <div className="sub-panel">
              <p className="muted" style={{ margin: 0 }}>
                No RFQs recorded yet. Pick a quick demo scenario or paste a French request to
                begin.
              </p>
            </div>
          ) : (
            <div className="recent-list">
              {recentRfqs.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className="recent-item"
                  onClick={() => onOpenRfq(item.id)}
                >
                  <div className="line-item-top">
                    <strong>
                      RFQ #{item.id} · {item.customer}
                    </strong>
                    <span
                      className={`badge ${
                        item.latest_quote_status === "APPROVED"
                          ? "badge-emerald"
                          : item.ready_for_quote
                            ? "badge-sky"
                            : "badge-amber"
                      }`}
                    >
                      {item.latest_quote_status === "APPROVED"
                        ? "APPROVED"
                        : item.ready_for_quote
                          ? "READY"
                          : `${item.blocked_lines_count} BLOCKED`}
                    </span>
                  </div>
                  <div className="line-item-meta">
                    <span>
                      {item.lines_count} line{item.lines_count === 1 ? "" : "s"} · v{item.version} ·{" "}
                      <span className="mono">{item.source}</span>
                    </span>
                    <span>{formatTimestamp(item.created_at).slice(0, 16)}</span>
                  </div>
                </button>
              ))}
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
