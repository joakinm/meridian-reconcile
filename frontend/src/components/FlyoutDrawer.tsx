import { useEffect, useRef, useState, type ReactNode } from "react";
import { Check, Copy, Filter, X } from "lucide-react";
import type { DrawerPayload } from "../types/api";
import { formatEurDisplay, formatTimestamp, humanizeLabel } from "../utils/format";
import { Badge, auditStatusTone, decisionTone, hitlStatusTone } from "./StatusBadge";

interface FlyoutDrawerProps {
  payload: DrawerPayload | null;
  onClose: () => void;
  onFilterCorrelation?: (correlationId: string) => void;
}

type DrawerTab = "summary" | "evidence" | "json";

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function FlyoutDrawer({ payload, onClose, onFilterCorrelation }: FlyoutDrawerProps) {
  const [activeTab, setActiveTab] = useState<DrawerTab>("summary");
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const drawerRef = useRef<HTMLElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    setActiveTab("summary");
  }, [payload]);

  useEffect(() => {
    if (!payload) {
      if (previousFocusRef.current) {
        previousFocusRef.current.focus();
        previousFocusRef.current = null;
      }
      return;
    }

    const activeEl = document.activeElement;
    if (
      activeEl instanceof HTMLElement &&
      (!drawerRef.current || !drawerRef.current.contains(activeEl))
    ) {
      previousFocusRef.current = activeEl;
    }
    closeButtonRef.current?.focus();

    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key === "Tab" && drawerRef.current) {
        const focusables = Array.from(
          drawerRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
        );
        if (focusables.length === 0) {
          e.preventDefault();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const current = document.activeElement as HTMLElement | null;

        if (e.shiftKey) {
          if (!current || current === first || !drawerRef.current.contains(current)) {
            e.preventDefault();
            last.focus();
          }
        } else if (!current || current === last || !drawerRef.current.contains(current)) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [payload, onClose]);

  if (!payload) return null;

  const isAudit = payload.kind === "audit";
  const event = isAudit ? payload.event : null;
  const line = isAudit ? payload.linkedLine : payload.line;

  const rawJson = JSON.stringify(isAudit ? payload.event : payload.line, null, 2);
  const literalEvidence =
    line?.literal_evidence ??
    (typeof event?.details.literal_evidence === "string"
      ? event.details.literal_evidence
      : null);
  const rawDocumentText =
    (!isAudit && payload.rawText) ||
    (typeof event?.details.raw_document_text === "string"
      ? event.details.raw_document_text
      : null);

  const correlationId = event?.correlation_id ?? line?.correlation_id ?? "";
  const title = event
    ? event.event_type
    : line
      ? `${line.delivery_note_id} · ${line.product_id}`
      : "Details";
  const subtitle = event ? event.event_id : line?.line_id ?? "";

  async function copyValue(key: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(null), 1500);
    } catch {
      // Clipboard may be restricted in non-HTTPS contexts
    }
  }

  return (
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true" aria-label="Activity details">
      <div
        className="fixed inset-0 bg-slate-900/25 transition-opacity"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        ref={drawerRef}
        className="relative z-10 flex h-full w-full max-w-[540px] flex-col border-l border-[#E0E0E0] bg-white shadow-2xl"
      >
        {/* Header */}
        <div className="flex items-start justify-between border-b border-[#E0E0E0] px-5 py-4">
          <div className="min-w-0 pr-3">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-[#616161]">
              {isAudit ? "Audit Event Details" : "Reconciled Claim Line Details"}
            </p>
            <h2 className="mt-1 truncate text-base font-semibold text-[#242424]">{title}</h2>
            <p className="mt-0.5 font-mono text-xs text-[#616161]">{subtitle}</p>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            className="rounded p-1.5 text-[#616161] hover:bg-slate-100 hover:text-[#242424]"
            aria-label="Close drawer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Entra ID 3-tab strip */}
        <div className="flex border-b border-[#E0E0E0] px-5">
          {(
            [
              { id: "summary", label: "Financial Summary" },
              { id: "evidence", label: "Literal Evidence" },
              { id: "json", label: "Raw JSON" }
            ] as const
          ).map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`-mb-px border-b-2 px-3 py-2.5 text-xs font-semibold transition-colors ${
                  active
                    ? "border-[#0F6CBD] text-[#0F6CBD]"
                    : "border-transparent text-[#616161] hover:text-[#242424]"
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        {/* Scrollable body */}
        <div className="flex-1 overflow-y-auto px-5 py-4">
          {activeTab === "summary" && (
            <div className="space-y-4">
              {/* Status bar */}
              <div className="flex flex-wrap items-center gap-2">
                {event && <Badge tone={auditStatusTone(event.status)}>{event.status}</Badge>}
                {line && <Badge tone={decisionTone(line.decision)}>{line.decision}</Badge>}
                {line?.hitl_status && (
                  <Badge tone={hitlStatusTone(line.hitl_status)}>HITL: {line.hitl_status}</Badge>
                )}
                {(event?.cache_status || line?.cache_status) && (
                  <Badge tone="blue">CACHE: {event?.cache_status ?? line?.cache_status}</Badge>
                )}
              </div>

              {event && (
                <div className="rounded border border-[#E0E0E0] bg-[#FAF9F8] p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                    Event Summary
                  </p>
                  <p className="mt-1 text-xs leading-relaxed text-[#242424]">{event.summary}</p>
                </div>
              )}

              {line && (
                <div className="rounded border border-[#E0E0E0] bg-[#FAF9F8] p-3">
                  <div className="flex items-baseline justify-between">
                    <span className="text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                      Calculated Exposure
                    </span>
                    <span
                      className={`font-mono text-lg font-semibold tabular-nums ${
                        Number(line.calculated_eur) < 0 ? "text-rose-700" : "text-[#242424]"
                      }`}
                    >
                      {formatEurDisplay(line.calculated_eur)}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs leading-relaxed text-[#424242]">{line.reason}</p>
                </div>
              )}

              <dl className="divide-y divide-[#EBEBEB] rounded border border-[#E0E0E0]">
                {event && (
                  <>
                    <DetailRow label="Timestamp" value={formatTimestamp(event.timestamp)} mono />
                    <DetailRow label="Actor" value={`${event.actor_type} (${event.actor_id})`} mono />
                  </>
                )}
                <DetailRow
                  label="Correlation ID"
                  value={correlationId}
                  mono
                  action={
                    correlationId && onFilterCorrelation ? (
                      <button
                        type="button"
                        onClick={() => {
                          onFilterCorrelation(correlationId);
                          onClose();
                        }}
                        className="inline-flex items-center gap-1 rounded border border-[#CFE4FA] bg-[#EBF3FC] px-2 py-0.5 text-[11px] font-semibold text-[#0F6CBD] hover:bg-[#DCEAF9]"
                      >
                        <Filter className="h-3 w-3" /> Trace
                      </button>
                    ) : null
                  }
                />
                {(() => {
                  const fileName = event?.file_name ?? line?.file_name;
                  const fileSha = event?.file_sha256 ?? line?.file_sha256;
                  return (
                    <>
                      {fileName && <DetailRow label="Source File" value={fileName} mono />}
                      {fileSha && (
                        <DetailRow
                          label="SHA-256"
                          value={fileSha}
                          mono
                          action={
                            <button
                              type="button"
                              onClick={() => void copyValue("sha", fileSha)}
                        className="inline-flex items-center gap-1 rounded border border-[#E0E0E0] px-1.5 py-0.5 text-[11px] text-[#616161] hover:bg-slate-50"
                      >
                              {copiedKey === "sha" ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
                            </button>
                          }
                        />
                      )}
                    </>
                  );
                })()}
                {(() => {
                  const rc = event?.rule_code ?? line?.rule_code;
                  return rc ? <DetailRow label="Rule Code" value={rc} mono /> : null;
                })()}
                {line && (
                  <>
                    <DetailRow label="Client" value={line.client_id} mono />
                    <DetailRow
                      label="Delivery Note"
                      value={
                        line.confirmed_delivery_note_id
                          ? `${line.delivery_note_id} -> confirmed ${line.confirmed_delivery_note_id}`
                          : line.candidate_delivery_note_id
                            ? `${line.delivery_note_id} (candidate: ${line.candidate_delivery_note_id})`
                            : line.delivery_note_id
                      }
                      mono
                    />
                    <DetailRow label="Product / Type" value={`${line.product_id} · ${humanizeLabel(line.claim_type)}`} />
                    <DetailRow label="Claimed Kg / Shrinkage" value={`${line.claimed_kg} kg (${line.shrinkage_pct}%)`} mono />
                    <DetailRow label="Action Type" value={humanizeLabel(line.action_type)} />
                    <DetailRow label="AI Confidence" value={`${(line.confidence * 100).toFixed(0)}%`} mono />
                    <DetailRow
                      label="Carrier / Origin Hub"
                      value={line.carrier || line.origin_hub ? `${line.carrier ?? "—"} / ${line.origin_hub ?? "—"}` : "—"}
                    />
                    <DetailRow label="Extraction Source" value={line.extraction_source} mono />
                    {line.reviewer_id && (
                      <DetailRow label="Reviewer" value={line.reviewer_id} mono />
                    )}
                    {line.resolution_note && (
                      <DetailRow label="Resolution Note" value={line.resolution_note} />
                    )}
                  </>
                )}
              </dl>
            </div>
          )}

          {activeTab === "evidence" && (
            <div className="space-y-4">
              <section className="rounded border border-[#E0E0E0] bg-[#FAF9F8] p-4">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                  Extracted Literal Quote
                </p>
                {literalEvidence ? (
                  <blockquote className="mt-2 border-l-2 border-[#0F6CBD] pl-3 text-xs leading-relaxed text-[#242424]">
                    {literalEvidence}
                  </blockquote>
                ) : (
                  <p className="mt-2 text-xs text-[#616161]">
                    This audit event does not attach a document quote (e.g., rule update or duplicate file block).
                  </p>
                )}
              </section>

              <section className="rounded border border-[#E0E0E0] bg-white p-4">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                  Source Document Text Snapshot
                </p>
                {rawDocumentText ? (
                  <pre className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-3 font-mono text-[11px] leading-relaxed text-slate-800 border border-slate-200">
                    {rawDocumentText}
                  </pre>
                ) : (
                  <p className="mt-2 text-xs text-[#616161]">
                    Open the corresponding <span className="font-mono text-[#242424]">DOCUMENT_EXTRACTED</span> event in Audit Logs to inspect the full parsed document text.
                  </p>
                )}
              </section>
            </div>
          )}

          {activeTab === "json" && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                  Immutable JSON Contract
                </p>
                <button
                  type="button"
                  onClick={() => void copyValue("json", rawJson)}
                  className="inline-flex items-center gap-1.5 rounded border border-[#E0E0E0] bg-white px-2.5 py-1 text-xs font-medium text-[#242424] hover:bg-slate-50"
                >
                  {copiedKey === "json" ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-emerald-600" /> Copied
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" /> Copy JSON
                    </>
                  )}
                </button>
              </div>
              <pre className="overflow-auto rounded border border-slate-800 bg-[#0F172A] p-3.5 font-mono text-[11px] leading-relaxed text-slate-100">
                {rawJson}
              </pre>
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}

function DetailRow({
  label,
  value,
  mono,
  action
}: {
  label: string;
  value: string;
  mono?: boolean;
  action?: ReactNode;
}) {
  return (
    <div className="grid grid-cols-[148px_1fr] items-start gap-2 px-3 py-2 text-xs">
      <dt className="font-medium text-[#616161]">{label}</dt>
      <dd className="flex items-start justify-between gap-2 min-w-0">
        <span className={`break-all text-[#242424] ${mono ? "font-mono text-[11px]" : ""}`}>
          {value}
        </span>
        {action && <span className="shrink-0">{action}</span>}
      </dd>
    </div>
  );
}
