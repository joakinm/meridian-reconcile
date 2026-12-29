/**
 * Display-only formatters.
 * Per INV-01, no financial math or rounding rules execute in the browser.
 * All authoritative EUR and percentage values arrive as exact Decimal strings from Python.
 */

export function formatEurDisplay(value: string): string {
  const numeric = Number(value);
  if (Number.isNaN(numeric)) return `${value} EUR`;
  return new Intl.NumberFormat("en-IE", {
    style: "currency",
    currency: "EUR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  }).format(numeric);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatTimestamp(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return new Intl.DateTimeFormat("en-GB", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false
  }).format(parsed);
}

export function shortHash(sha: string | null, len = 10): string {
  if (!sha) return "—";
  return sha.length <= len ? sha : `${sha.slice(0, len)}...`;
}

export function humanizeLabel(code: string): string {
  return code
    .toLowerCase()
    .split("_")
    .map((part) => (part ? part[0].toUpperCase() + part.slice(1) : ""))
    .join(" ");
}
