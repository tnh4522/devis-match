import type { EvidenceItem } from "../types";

interface EvidenceTextProps {
  text: string;
  evidence: EvidenceItem[];
}

function categoryClass(field: string): string {
  if (field === "client_ref") return "ev-mark ev-mark--ref";
  if (field === "requested" || field === "unit" || field === "boxes_requested") {
    return "ev-mark ev-mark--qty";
  }
  return "ev-mark ev-mark--spec";
}

export function EvidenceText({ text, evidence }: EvidenceTextProps) {
  // Keep valid, non-overlapping spans inside [0, text.length] (skip synthetic 0-length manual spans).
  const valid = evidence
    .filter(
      (item) =>
        Number.isInteger(item.start) &&
        Number.isInteger(item.end) &&
        item.start >= 0 &&
        item.end > item.start &&
        item.end <= text.length &&
        item.method !== "manual_override",
    )
    .sort((a, b) => a.start - b.start || b.end - a.end);

  const selected: EvidenceItem[] = [];
  let cursor = 0;
  for (const item of valid) {
    if (item.start >= cursor) {
      selected.push(item);
      cursor = item.end;
    }
  }

  if (selected.length === 0) {
    return <div className="verbatim-box">{text}</div>;
  }

  const parts: Array<{ key: string; content: string; item?: EvidenceItem }> = [];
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
            className={categoryClass(part.item.field)}
            title={`${part.item.field} = ${
              typeof part.item.value === "object" && part.item.value !== null
                ? JSON.stringify(part.item.value)
                : String(part.item.value)
            } (${part.item.method})`}
          >
            {part.content}
            <span className="ev-tag">{part.item.field}</span>
          </mark>
        ) : (
          <span key={part.key}>{part.content}</span>
        ),
      )}
    </div>
  );
}
