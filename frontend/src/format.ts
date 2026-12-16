import type { ConsentStatus, ErpExportStatus, RouteStatus } from "./types";

export function formatEurFromCents(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return "—";
  return `${(cents / 100).toFixed(2)} EUR`;
}

export function formatInt(value: number | null | undefined, suffix = ""): string {
  if (value === null || value === undefined) return "—";
  const formatted = value.toLocaleString("en-US");
  return suffix ? `${formatted} ${suffix}` : formatted;
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

export function routeBadgeClass(route: RouteStatus | undefined): string {
  switch (route) {
    case "DRAFT":
      return "badge badge-emerald";
    case "PACK_REVIEW":
      return "badge badge-amber";
    case "CLARIFY":
      return "badge badge-sky";
    case "CONFLICT":
      return "badge badge-rose";
    case "NO_MATCH":
      return "badge badge-slate";
    case "TECHNICAL_ERROR":
      return "badge badge-red";
    default:
      return "badge badge-slate";
  }
}

export function consentBadgeClass(status: ConsentStatus): string {
  switch (status) {
    case "ACCEPTED":
      return "badge badge-emerald";
    case "REJECTED":
      return "badge badge-rose";
    case "INVALIDATED":
      return "badge badge-amber";
    default:
      return "badge badge-slate";
  }
}

export function quoteBadgeClass(status: string): string {
  switch (status) {
    case "APPROVED":
      return "badge badge-emerald";
    case "PENDING_APPROVAL":
      return "badge badge-amber";
    case "SUPERSEDED":
      return "badge badge-slate";
    case "REJECTED":
      return "badge badge-rose";
    default:
      return "badge badge-slate";
  }
}

export function erpBadgeClass(status: ErpExportStatus): string {
  switch (status) {
    case "SUCCEEDED":
      return "badge badge-emerald";
    case "PENDING":
      return "badge badge-sky";
    case "UNKNOWN":
      return "badge badge-amber";
    case "FAILED":
      return "badge badge-rose";
  }
}
