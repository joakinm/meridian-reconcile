import { AlertTriangle, ShieldCheck } from "lucide-react";
import type { ClaimLine, RiskPattern } from "../types/api";
import { humanizeLabel } from "../utils/format";
import { Badge, severityTone } from "../components/StatusBadge";

interface RiskPatternsViewProps {
  patterns: RiskPattern[];
  lines: ClaimLine[];
  onInspectLine: (line: ClaimLine) => void;
}

export function RiskPatternsView({ patterns, lines, onInspectLine }: RiskPatternsViewProps) {
  const lineMap = new Map(lines.map((l) => [l.line_id, l]));

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-semibold text-[#242424]">Risk &amp; Pattern Detections</h1>
        <p className="text-xs text-[#616161]">
          Deterministic anomalies computed over persisted claims (carrier/hub concentration and near-tolerance probing).
        </p>
      </div>

      {patterns.length === 0 ? (
        <div className="rounded border border-[#E0E0E0] bg-white p-8 text-center">
          <ShieldCheck className="mx-auto h-6 w-6 text-emerald-600" />
          <p className="mt-2 text-sm font-semibold text-[#242424]">No risk patterns active</p>
          <p className="mt-1 text-xs text-[#616161]">
            Process the Meridian seed dataset in Claims &amp; Ingest to surface PAT-01 and PAT-02 anomalies.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {patterns.map((pat) => (
            <article key={pat.pattern_id} className="rounded border border-[#E0E0E0] bg-white p-5 shadow-sm">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2">
                    <AlertTriangle
                      className={`h-4 w-4 ${pat.severity === "HIGH" ? "text-rose-600" : "text-amber-600"}`}
                    />
                    <span className="font-mono text-xs font-semibold text-[#616161]">
                      {pat.pattern_id}
                    </span>
                    <Badge tone={severityTone(pat.severity)}>{pat.severity}</Badge>
                  </div>
                  <h2 className="mt-1.5 text-base font-semibold text-[#242424]">{pat.entity}</h2>
                  <p className="mt-0.5 text-[11px] font-medium uppercase tracking-wide text-[#616161]">
                    {humanizeLabel(pat.type)}
                  </p>
                </div>
              </div>

              <p className="mt-3 text-xs leading-relaxed text-[#424242]">{pat.description}</p>

              {/* Metrics grid */}
              <div className="mt-4 grid grid-cols-2 gap-2 rounded border border-[#EBEBEB] bg-[#FAF9F8] p-3">
                {Object.entries(pat.metrics).map(([key, val]) => (
                  <div key={key} className="min-w-0">
                    <p className="text-[10px] font-semibold uppercase tracking-wide text-[#616161]">
                      {humanizeLabel(key)}
                    </p>
                    <p className="mt-0.5 font-mono text-xs font-semibold text-[#242424] break-all">
                      {Array.isArray(val) ? val.join(", ") : String(val)}
                    </p>
                  </div>
                ))}
              </div>

              {/* Linked delivery notes / lines */}
              <div className="mt-4 space-y-2">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                  Linked Delivery Notes &amp; Claim Lines
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {pat.linked_line_ids.map((lineId) => {
                    const matched = lineMap.get(lineId);
                    if (!matched) {
                      return (
                        <span
                          key={lineId}
                          className="rounded border border-[#E0E0E0] bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-[#616161]"
                        >
                          {lineId}
                        </span>
                      );
                    }
                    return (
                      <button
                        key={lineId}
                        type="button"
                        onClick={() => onInspectLine(matched)}
                        className="rounded border border-[#CFE4FA] bg-[#EBF3FC] px-2 py-0.5 font-mono text-[11px] font-medium text-[#0F6CBD] hover:bg-[#DCEAF9]"
                      >
                        {matched.delivery_note_id} ({matched.shrinkage_pct}%)
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="mt-4 border-t border-[#EBEBEB] pt-3">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                  Recommended Operational Action
                </p>
                <p className="mt-1 text-xs text-[#242424]">{pat.recommended_action}</p>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
