import { ArrowRight, Play, RefreshCw, ShieldAlert } from "lucide-react";
import type { AuditLogEvent, OverviewMetrics, RiskPattern, ViewId } from "../types/api";
import { formatEurDisplay, formatTimestamp } from "../utils/format";
import { Badge, auditStatusTone, severityTone } from "../components/StatusBadge";

interface OverviewViewProps {
  overview: OverviewMetrics | null;
  patterns: RiskPattern[];
  recentLogs: AuditLogEvent[];
  busy: boolean;
  onProcessSeed: () => void;
  onReEvaluate: () => void;
  onNavigate: (view: ViewId) => void;
  onInspectAudit: (event: AuditLogEvent) => void;
}

export function OverviewView({
  overview,
  patterns,
  recentLogs,
  busy,
  onProcessSeed,
  onReEvaluate,
  onNavigate,
  onInspectAudit
}: OverviewViewProps) {
  if (!overview || overview.total_claim_lines === 0) {
    return (
      <div className="rounded border border-[#E0E0E0] bg-white p-8">
        <div className="max-w-2xl">
          <Badge tone="blue">Zero-Key Replay Benchmark Ready</Badge>
          <h1 className="mt-3 text-xl font-semibold text-[#242424]">
            Meridian Reconcile — Operations &amp; Audit Overview
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-[#616161]">
            No claim files have been evaluated yet. Run the 11 heterogeneous seed documents
            (PDF, multi-sheet Excel, RFC-822 EML, and TXT dock logs) through the cached AI
            extraction layer and Python deterministic <span className="font-mono text-[#242424]">Decimal</span> engine
            at zero token cost.
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={busy}
              onClick={onProcessSeed}
              className="inline-flex items-center gap-2 rounded bg-[#0F6CBD] px-4 py-2 text-xs font-semibold text-white hover:bg-[#115EA3] disabled:opacity-60"
            >
              <Play className="h-3.5 w-3.5" />
              {busy ? "Processing batch..." : "Process 11 Seed Files (0 Tokens)"}
            </button>
            <button
              type="button"
              onClick={() => onNavigate("rules")}
              className="inline-flex items-center gap-1.5 rounded border border-[#E0E0E0] bg-white px-4 py-2 text-xs font-semibold text-[#242424] hover:bg-slate-50"
            >
              Inspect Client Rules
            </button>
          </div>
        </div>
      </div>
    );
  }

  const total = Math.max(overview.total_claim_lines, 1);
  const autoApprovedPct = (overview.auto_approved_lines / total) * 100;
  const autoRejectedPct = (overview.auto_rejected_lines / total) * 100;
  const hitlPct = (overview.human_review_lines / total) * 100;

  return (
    <div className="space-y-4">
      {/* Section Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-[#242424]">Overview</h1>
          <p className="text-xs text-[#616161]">
            {overview.total_files_processed} files · {overview.total_claim_lines} evaluated claim lines ·{" "}
            {overview.audit_events_count} immutable audit events
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={onReEvaluate}
            className="inline-flex items-center gap-1.5 rounded border border-[#E0E0E0] bg-white px-3 py-1.5 text-xs font-semibold text-[#242424] hover:bg-slate-50 disabled:opacity-60"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
            Re-evaluate (0 Tokens)
          </button>
          <button
            type="button"
            onClick={() => onNavigate("hitl")}
            className="inline-flex items-center gap-1.5 rounded bg-[#0F6CBD] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#115EA3]"
          >
            Review HITL Queue ({overview.pending_hitl_count})
          </button>
        </div>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4 xl:grid-cols-7">
        <KpiCard
          label="Autonomy Rate"
          value={`${overview.autonomous_rate_pct.toFixed(2)}%`}
          sub={`${overview.autonomous_lines} of ${overview.total_claim_lines} lines`}
          accent="text-[#0F6CBD]"
        />
        <KpiCard
          label="Auto-Approved"
          value={formatEurDisplay(overview.auto_approved_eur)}
          sub={`${overview.auto_approved_lines} approved · ${overview.auto_rejected_lines} rejected`}
          accent="text-emerald-700"
        />
        <KpiCard
          label="HITL Approved"
          value={formatEurDisplay(overview.hitl_approved_eur)}
          sub={
            Number(overview.hitl_approved_eur) > 0
              ? `Total approved: ${formatEurDisplay(overview.total_approved_eur)}`
              : "Manual review payouts"
          }
          accent="text-emerald-700"
        />
        <KpiCard
          label="HITL Pending"
          value={formatEurDisplay(overview.hitl_pending_eur)}
          sub={`${overview.pending_hitl_count} open (${overview.on_hold_hitl_count} on hold)`}
          accent="text-amber-700"
        />
        <KpiCard
          label="Underbilled Detected"
          value={formatEurDisplay(overview.negative_balance_detected_eur)}
          sub="Commercial rebill decision"
          accent="text-rose-700"
        />
        <KpiCard
          label="Cache Hit Rate"
          value={`${overview.cache_hit_rate_pct.toFixed(1)}%`}
          sub="SHA-256 extraction reuse"
          accent="text-[#242424]"
        />
        <KpiCard
          label="Blocked Duplicates"
          value={String(overview.blocked_duplicate_uploads)}
          sub="INV-02 ingest guard"
          accent="text-[#242424]"
        />
      </div>

      {/* Decision Mix & Risk Snapshot */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <section className="rounded border border-[#E0E0E0] bg-white p-4 lg:col-span-2">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[#242424]">Deterministic Outcome Distribution</h2>
            <button
              type="button"
              onClick={() => onNavigate("claims")}
              className="inline-flex items-center gap-1 text-xs font-semibold text-[#0F6CBD] hover:underline"
            >
              View claims <ArrowRight className="h-3 w-3" />
            </button>
          </div>

          {/* Stacked bar */}
          <div className="mt-3 flex h-3 w-full overflow-hidden rounded-sm bg-slate-100">
            <div
              style={{ width: `${autoApprovedPct}%` }}
              className="bg-emerald-600 transition-all"
              title={`AUTO_APPROVED: ${overview.auto_approved_lines}`}
            />
            <div
              style={{ width: `${autoRejectedPct}%` }}
              className="bg-slate-400 transition-all"
              title={`AUTO_REJECTED: ${overview.auto_rejected_lines}`}
            />
            <div
              style={{ width: `${hitlPct}%` }}
              className="bg-amber-500 transition-all"
              title={`HUMAN_REVIEW: ${overview.human_review_lines}`}
            />
          </div>
          <div className="mt-2.5 flex flex-wrap gap-4 text-xs text-[#616161]">
            <LegendDot color="bg-emerald-600" label={`Auto Approved (${overview.auto_approved_lines})`} />
            <LegendDot color="bg-slate-400" label={`Auto Rejected (${overview.auto_rejected_lines})`} />
            <LegendDot color="bg-amber-500" label={`Human Review (${overview.human_review_lines})`} />
          </div>

          {/* Rule breakdown */}
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[#E0E0E0] text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                  <th className="py-1.5 pr-3">Rule Code</th>
                  <th className="py-1.5 pr-3 text-right">Count</th>
                  <th className="py-1.5 w-36">Share</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#F0F0F0]">
                {overview.breakdown_by_rule.slice(0, 8).map((item) => {
                  const pct = (item.count / total) * 100;
                  return (
                    <tr key={item.rule_code}>
                      <td className="py-1.5 pr-3 font-mono text-[11px] text-[#242424]">{item.rule_code}</td>
                      <td className="py-1.5 pr-3 text-right font-mono tabular-nums text-[#242424]">
                        {item.count}
                      </td>
                      <td className="py-1.5">
                        <div className="h-1.5 w-full rounded-sm bg-slate-100">
                          <div className="h-1.5 rounded-sm bg-[#0F6CBD]" style={{ width: `${pct}%` }} />
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>

        <section className="rounded border border-[#E0E0E0] bg-white p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[#242424]">Active Risk Detections</h2>
            <button
              type="button"
              onClick={() => onNavigate("risk")}
              className="inline-flex items-center gap-1 text-xs font-semibold text-[#0F6CBD] hover:underline"
            >
              Inspect <ArrowRight className="h-3 w-3" />
            </button>
          </div>
          <div className="mt-3 space-y-2.5">
            {patterns.length === 0 ? (
              <p className="text-xs text-[#616161]">No recurring anomalies detected in current batch.</p>
            ) : (
              patterns.map((pat) => (
                <div
                  key={pat.pattern_id}
                  className="rounded border border-[#E0E0E0] bg-[#FAF9F8] p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#242424]">
                      <ShieldAlert className="h-3.5 w-3.5 text-rose-600" />
                      {pat.pattern_id}
                    </span>
                    <Badge tone={severityTone(pat.severity)}>{pat.severity}</Badge>
                  </div>
                  <p className="mt-1 font-mono text-[11px] font-medium text-[#242424]">{pat.entity}</p>
                  <p className="mt-1 text-[11px] leading-relaxed text-[#616161]">{pat.description}</p>
                </div>
              ))
            )}
          </div>
        </section>
      </div>

      {/* Recent Audit Stream */}
      <section className="rounded border border-[#E0E0E0] bg-white">
        <div className="flex items-center justify-between border-b border-[#E0E0E0] px-4 py-3">
          <h2 className="text-sm font-semibold text-[#242424]">Recent Audit Activity</h2>
          <button
            type="button"
            onClick={() => onNavigate("audit")}
            className="inline-flex items-center gap-1 text-xs font-semibold text-[#0F6CBD] hover:underline"
          >
            Full audit log <ArrowRight className="h-3 w-3" />
          </button>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-[#E0E0E0] bg-[#FAF9F8] text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                <th className="px-4 py-2">Timestamp</th>
                <th className="px-3 py-2">Event</th>
                <th className="px-3 py-2">Actor</th>
                <th className="px-3 py-2">Status</th>
                <th className="px-3 py-2">Summary</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#F0F0F0]">
              {recentLogs.slice(0, 6).map((evt) => (
                <tr
                  key={evt.event_id}
                  onClick={() => onInspectAudit(evt)}
                  className="cursor-pointer hover:bg-[#F5F9FE]"
                >
                  <td className="whitespace-nowrap px-4 py-2 font-mono text-[11px] text-[#616161]">
                    {formatTimestamp(evt.timestamp)}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] font-medium text-[#242424]">
                    {evt.event_type}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-[#616161]">
                    {evt.actor_type}
                  </td>
                  <td className="px-3 py-2">
                    <Badge tone={auditStatusTone(evt.status)}>{evt.status}</Badge>
                  </td>
                  <td className="px-3 py-2 text-[#424242] truncate max-w-md">{evt.summary}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function KpiCard({
  label,
  value,
  sub,
  accent
}: {
  label: string;
  value: string;
  sub: string;
  accent: string;
}) {
  return (
    <div className="rounded border border-[#E0E0E0] bg-white p-3.5">
      <p className="text-[11px] font-medium text-[#616161]">{label}</p>
      <p className={`mt-1 font-mono text-lg font-semibold tabular-nums ${accent}`}>{value}</p>
      <p className="mt-0.5 text-[11px] text-[#616161] truncate">{sub}</p>
    </div>
  );
}

function LegendDot({ color, label }: { color: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className={`h-2.5 w-2.5 rounded-sm ${color}`} />
      {label}
    </span>
  );
}
