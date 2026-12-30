import { useState } from "react";
import { CheckCircle2, PauseCircle, XCircle } from "lucide-react";
import type { ClaimLine, HitlAction } from "../types/api";
import { formatEurDisplay, humanizeLabel } from "../utils/format";
import { Badge, hitlStatusTone } from "../components/StatusBadge";

interface HitlQueueViewProps {
  items: ClaimLine[];
  reviewerId: string;
  onResolve: (
    lineId: string,
    payload: { action: HitlAction; note?: string; confirmed_delivery_note_id?: string }
  ) => Promise<void>;
  onInspectLine: (line: ClaimLine) => void;
}

export function HitlQueueView({
  items,
  reviewerId,
  onResolve,
  onInspectLine
}: HitlQueueViewProps) {
  const [showResolved, setShowResolved] = useState(false);

  const openItems = items.filter(
    (item) => item.hitl_status === "PENDING" || item.hitl_status === "ON_HOLD"
  );
  const resolvedItems = items.filter(
    (item) => item.hitl_status === "APPROVED" || item.hitl_status === "REJECTED"
  );
  const visible = showResolved ? items : openItems;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-[#242424]">HITL Exception Queue</h1>
          <p className="text-xs text-[#616161]">
            Acting as <span className="font-mono text-[#242424]">{reviewerId}</span> ·{" "}
            <span className="font-semibold text-amber-700">{openItems.length} open</span> ·{" "}
            {resolvedItems.length} resolved. Hold (<span className="italic">Mantener</span>) sends a ticket to the tail of the queue with a required note.
          </p>
        </div>
        <label className="inline-flex cursor-pointer items-center gap-2 rounded border border-[#E0E0E0] bg-white px-3 py-1.5 text-xs font-medium text-[#242424]">
          <input
            type="checkbox"
            checked={showResolved}
            onChange={(e) => setShowResolved(e.target.checked)}
            className="h-3.5 w-3.5 rounded border-slate-300 text-[#0F6CBD]"
          />
          Show resolved ({resolvedItems.length})
        </label>
      </div>

      {visible.length === 0 ? (
        <div className="rounded border border-[#E0E0E0] bg-white p-8 text-center">
          <CheckCircle2 className="mx-auto h-6 w-6 text-emerald-600" />
          <p className="mt-2 text-sm font-semibold text-[#242424]">No pending human-review exceptions</p>
          <p className="mt-1 text-xs text-[#616161]">
            Process the seed dataset or tighten client rules in Governance to inspect escalation cards.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {visible.map((item, idx) => (
            <HitlCard
              key={item.line_id}
              item={item}
              displayPosition={idx + 1}
              onResolve={onResolve}
              onInspectLine={onInspectLine}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function HitlCard({
  item,
  displayPosition,
  onResolve,
  onInspectLine
}: {
  item: ClaimLine;
  displayPosition: number;
  onResolve: HitlQueueViewProps["onResolve"];
  onInspectLine: (line: ClaimLine) => void;
}) {
  const [note, setNote] = useState(item.resolution_note ?? "");
  const [confirmedDn, setConfirmedDn] = useState(
    item.confirmed_delivery_note_id ?? item.candidate_delivery_note_id ?? ""
  );
  const [submitting, setSubmitting] = useState<HitlAction | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);

  const isClosed = item.hitl_status === "APPROVED" || item.hitl_status === "REJECTED";

  async function trigger(action: HitlAction) {
    setValidationError(null);
    if ((action === "HOLD" || action === "REJECT") && !note.trim()) {
      setValidationError(`A non-empty note is required for ${action}.`);
      return;
    }
    setSubmitting(action);
    try {
      await onResolve(item.line_id, {
        action,
        note: note.trim() || undefined,
        confirmed_delivery_note_id:
          action === "APPROVE" && confirmedDn.trim() ? confirmedDn.trim() : undefined
      });
    } finally {
      setSubmitting(null);
    }
  }

  return (
    <article className="rounded border border-[#E0E0E0] bg-white p-4 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#EBEBEB] pb-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-[11px] font-semibold text-[#616161]">
              #{displayPosition} · POS {item.queue_position}
            </span>
            <Badge tone={hitlStatusTone(item.hitl_status)}>{item.hitl_status ?? "PENDING"}</Badge>
            <Badge tone="slate">{item.rule_code}</Badge>
            {item.hold_count > 0 && <Badge tone="blue">Held {item.hold_count}x</Badge>}
          </div>
          <h2 className="mt-1.5 text-sm font-semibold text-[#242424]">
            {item.client_id} · {item.delivery_note_id} · {item.product_id}
          </h2>
          <p className="mt-0.5 font-mono text-[11px] text-[#616161]">{item.file_name}</p>
        </div>

        <div className="text-right">
          <p
            className={`font-mono text-lg font-semibold tabular-nums ${
              Number(item.calculated_eur) < 0 ? "text-rose-700" : "text-[#242424]"
            }`}
          >
            {formatEurDisplay(item.calculated_eur)}
          </p>
          <p className="text-[11px] font-medium text-[#616161]">{humanizeLabel(item.action_type)}</p>
        </div>
      </div>

      {/* Body */}
      <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-3">
        <div className="space-y-2 lg:col-span-2">
          <p className="text-xs leading-relaxed text-[#242424]">{item.reason}</p>
          <blockquote className="border-l-2 border-[#0F6CBD] bg-[#FAF9F8] px-3 py-2 text-[11px] leading-relaxed text-[#424242]">
            {item.literal_evidence}
          </blockquote>
        </div>

        <dl className="grid grid-cols-2 gap-x-3 gap-y-1.5 rounded border border-[#EBEBEB] bg-[#FAF9F8] p-3 text-[11px]">
          <dt className="text-[#616161]">Claimed Kg</dt>
          <dd className="text-right font-mono text-[#242424]">{item.claimed_kg} kg</dd>
          <dt className="text-[#616161]">Shrinkage %</dt>
          <dd className="text-right font-mono text-[#242424]">{item.shrinkage_pct}%</dd>
          <dt className="text-[#616161]">Confidence</dt>
          <dd className="text-right font-mono text-[#242424]">{(item.confidence * 100).toFixed(0)}%</dd>
          <dt className="text-[#616161]">Carrier / Hub</dt>
          <dd
            className="text-right font-mono text-[#242424] truncate"
            title={
              item.carrier || item.origin_hub
                ? `${item.carrier ?? "—"} / ${item.origin_hub ?? "—"}`
                : "—"
            }
          >
            {item.carrier || item.origin_hub
              ? `${item.carrier ?? "—"} / ${item.origin_hub ?? "—"}`
              : "—"}
          </dd>
        </dl>
      </div>

      {/* Actions */}
      <div className="mt-3 flex flex-col gap-2.5 border-t border-[#EBEBEB] pt-3">
        {!isClosed ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={note}
                onChange={(e) => {
                  setNote(e.target.value);
                  if (validationError) setValidationError(null);
                }}
                placeholder="Resolution note (required for Hold or Reject)..."
                className="min-w-[260px] flex-1 rounded border border-[#E0E0E0] px-2.5 py-1.5 text-xs text-[#242424] focus:border-[#0F6CBD] focus:outline-none"
              />
              {item.candidate_delivery_note_id && (
                <input
                  type="text"
                  value={confirmedDn}
                  onChange={(e) => setConfirmedDn(e.target.value)}
                  placeholder="Confirm DN override"
                  aria-label="Confirmed delivery note override"
                  className="w-40 rounded border border-amber-300 bg-amber-50/40 px-2.5 py-1.5 font-mono text-xs text-[#242424] focus:border-[#0F6CBD] focus:outline-none"
                />
              )}
            </div>
            {validationError && <p className="text-[11px] font-medium text-rose-700">{validationError}</p>}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={submitting !== null}
                  onClick={() => void trigger("APPROVE")}
                  className="inline-flex items-center gap-1.5 rounded bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-60"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  Approve
                </button>
                <button
                  type="button"
                  disabled={submitting !== null}
                  onClick={() => void trigger("REJECT")}
                  className="inline-flex items-center gap-1.5 rounded border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-60"
                >
                  <XCircle className="h-3.5 w-3.5" />
                  Reject
                </button>
                <button
                  type="button"
                  disabled={submitting !== null}
                  onClick={() => void trigger("HOLD")}
                  className="inline-flex items-center gap-1.5 rounded border border-[#CFE4FA] bg-[#EBF3FC] px-3 py-1.5 text-xs font-semibold text-[#0F6CBD] hover:bg-[#DCEAF9] disabled:opacity-60"
                >
                  <PauseCircle className="h-3.5 w-3.5" />
                  Hold (Move to Tail)
                </button>
              </div>
              <button
                type="button"
                onClick={() => onInspectLine(item)}
                className="text-xs font-semibold text-[#0F6CBD] hover:underline"
              >
                Inspect full record
              </button>
            </div>
          </>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#616161]">
            <span>
              Resolved by <span className="font-mono text-[#242424]">{item.reviewer_id}</span>
              {item.resolution_note ? ` — "${item.resolution_note}"` : ""}
              {item.confirmed_delivery_note_id ? ` · Confirmed DN: ${item.confirmed_delivery_note_id}` : ""}
            </span>
            <button
              type="button"
              onClick={() => onInspectLine(item)}
              className="font-semibold text-[#0F6CBD] hover:underline"
            >
              Inspect record
            </button>
          </div>
        )}
      </div>
    </article>
  );
}
