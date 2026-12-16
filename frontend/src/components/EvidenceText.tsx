import type { EvidenceItem, ExtraSpan } from "../types";

interface EvidenceTextProps {
  text: string;
  evidence: EvidenceItem[];
  negatedSpans?: ExtraSpan[];
  ambiguousMaterialSpans?: ExtraSpan[];
}

interface HighlightSpan {
  field: string;
  value: unknown;
  start: number;
  end: number;
  method: string;
  confidence?: number | null;
  kind: "normal" | "negated" | "ambig";
}

function categoryClass(item: HighlightSpan): string {
  if (item.kind === "negated") return "ev-mark ev-mark--neg";
  if (item.kind === "ambig") return "ev-mark ev-mark--ambig";
  if (item.field === "client_ref") return "ev-mark ev-mark--ref";
  if (item.field === "requested" || item.field === "unit" || item.field === "boxes_requested") {
    return "ev-mark ev-mark--qty";
  }
  return "ev-mark ev-mark--spec";
}

export function EvidenceText({
  text,
  evidence,
  negatedSpans,
  ambiguousMaterialSpans,
}: EvidenceTextProps) {
  const combined: HighlightSpan[] = [
    ...evidence
      .filter(
        (item) =>
          Number.isInteger(item.start) &&
          Number.isInteger(item.end) &&
          item.start >= 0 &&
          item.end > item.start &&
          item.end <= text.length &&
          item.method !== "manual_override",
      )
      .map((item) => ({
        field: item.field,
        value: item.value,
        start: item.start,
        end: item.end,
        method: item.method,
        confidence: item.confidence,
        kind: "normal" as const,
      })),
    ...(negatedSpans || [])
      .filter((s) => s.start >= 0 && s.end > s.start && s.end <= text.length)
      .map((s) => ({
        field: "negated",
        value: s.text,
        start: s.start,
        end: s.end,
        method: "ai_guard",
        confidence: s.confidence,
        kind: "negated" as const,
      })),
    ...(ambiguousMaterialSpans || [])
      .filter((s) => s.start >= 0 && s.end > s.start && s.end <= text.length)
      .map((s) => ({
        field: "inox_ambig",
        value: s.text,
        start: s.start,
        end: s.end,
        method: "ai_abstain",
        confidence: s.confidence,
        kind: "ambig" as const,
      })),
  ].sort((a, b) => a.start - b.start || b.end - a.end);

  const selected: HighlightSpan[] = [];
  let cursor = 0;
  for (const item of combined) {
    if (item.start >= cursor) {
      selected.push(item);
      cursor = item.end;
    }
  }

  if (selected.length === 0) {
    return <div className="verbatim-box">{text}</div>;
  }

  const parts: Array<{ key: string; content: string; item?: HighlightSpan }> = [];
  let pos = 0;
  for (const item of selected) {
    if (item.start > pos) {
      parts.push({ key: `t-${pos}`, content: text.slice(pos, item.start) });
    }
    parts.push({
      key: `e-${item.field}-${item.start}`,
      content: text.slice(item.start, item.end),
      item,
    });
    pos = item.end;
  }
  if (pos < text.length) {
    parts.push({ key: `t-${pos}`, content: text.slice(pos) });
  }

  return (
    <div className="verbatim-box" data-testid="verbatim-evidence">
      {parts.map((part) =>
        part.item ? (
          <mark
            key={part.key}
            className={categoryClass(part.item)}
            title={`${part.item.field} = ${
              typeof part.item.value === "object" && part.item.value !== null
                ? JSON.stringify(part.item.value)
                : String(part.item.value)
            } (${part.item.method}${
              part.item.confidence !== null && part.item.confidence !== undefined
                ? ` · ${(part.item.confidence * 100).toFixed(1)}%`
                : ""
            })`}
          >
            {part.content}
            <span className="ev-tag">
              {part.item.field}
              {part.item.confidence !== null && part.item.confidence !== undefined
                ? ` ${Math.round(part.item.confidence * 100)}%`
                : ""}
            </span>
          </mark>
        ) : (
          <span key={part.key}>{part.content}</span>
        ),
      )}
    </div>
  );
}
