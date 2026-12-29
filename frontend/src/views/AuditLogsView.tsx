import { RefreshCw, Search, X } from "lucide-react";
import type { AuditLogEvent } from "../types/api";
import { formatTimestamp, shortHash } from "../utils/format";
import { Badge, auditStatusTone } from "../components/StatusBadge";

interface AuditLogsViewProps {
  events: AuditLogEvent[];
  total: number;
  actorFilter: string;
  statusFilter: string;
  correlationFilter: string;
  busy: boolean;
  onActorChange: (value: string) => void;
  onStatusChange: (value: string) => void;
  onCorrelationChange: (value: string) => void;
  onRefresh: () => void;
  onInspectEvent: (event: AuditLogEvent) => void;
}

export function AuditLogsView({
  events,
  total,
  actorFilter,
  statusFilter,
  correlationFilter,
  busy,
  onActorChange,
  onStatusChange,
  onCorrelationChange,
  onRefresh,
  onInspectEvent
}: AuditLogsViewProps) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-[#242424]">Audit Logs</h1>
          <p className="text-xs text-[#616161]">
            Entra ID-style immutable event stream ({total} total events). Select any row to open the 3-tab inspection drawer.
          </p>
        </div>
        <button
          type="button"
          disabled={busy}
          onClick={onRefresh}
          className="inline-flex items-center gap-1.5 rounded border border-[#E0E0E0] bg-white px-3 py-1.5 text-xs font-semibold text-[#242424] hover:bg-slate-50 disabled:opacity-60"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {/* Filter Bar */}
      <div className="flex flex-wrap items-center gap-2 rounded border border-[#E0E0E0] bg-white p-3">
        <div className="relative min-w-[240px] flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[#616161]" />
          <input
            type="text"
            value={correlationFilter}
            onChange={(e) => onCorrelationChange(e.target.value)}
            placeholder="Filter by Correlation ID (e.g. CORR-...)"
            className="w-full rounded border border-[#E0E0E0] py-1.5 pl-8 pr-7 font-mono text-xs text-[#242424] focus:border-[#0F6CBD] focus:outline-none"
          />
          {correlationFilter && (
            <button
              type="button"
              onClick={() => onCorrelationChange("")}
              className="absolute right-2 top-2 text-[#616161] hover:text-[#242424]"
              aria-label="Clear correlation filter"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <select
          value={actorFilter}
          onChange={(e) => onActorChange(e.target.value)}
          className="rounded border border-[#E0E0E0] bg-white px-2.5 py-1.5 text-xs text-[#242424]"
          aria-label="Filter by actor type"
        >
          <option value="">All Actors</option>
          <option value="AI_ENGINE">AI_ENGINE</option>
          <option value="DETERMINISTIC_ENGINE">DETERMINISTIC_ENGINE</option>
          <option value="HUMAN_REVIEWER">HUMAN_REVIEWER</option>
        </select>

        <select
          value={statusFilter}
          onChange={(e) => onStatusChange(e.target.value)}
          className="rounded border border-[#E0E0E0] bg-white px-2.5 py-1.5 text-xs text-[#242424]"
          aria-label="Filter by status"
        >
          <option value="">All Statuses</option>
          <option value="SUCCESS">SUCCESS</option>
          <option value="ESCALATED">ESCALATED</option>
          <option value="BLOCKED">BLOCKED</option>
          <option value="ERROR">ERROR</option>
        </select>
      </div>

      {/* Table */}
      <div className="overflow-x-auto rounded border border-[#E0E0E0] bg-white">
        <table className="w-full text-left text-xs">
          <thead>
            <tr className="border-b border-[#E0E0E0] bg-[#FAF9F8] text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
              <th className="px-4 py-2.5">Timestamp</th>
              <th className="px-3 py-2.5">Correlation ID</th>
              <th className="px-3 py-2.5">Event Type</th>
              <th className="px-3 py-2.5">Actor</th>
              <th className="px-3 py-2.5">Status</th>
              <th className="px-3 py-2.5">Cache</th>
              <th className="px-3 py-2.5">File / SHA-256</th>
              <th className="px-3 py-2.5">Rule Code</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#F0F0F0]">
            {events.length === 0 ? (
              <tr>
                <td colSpan={8} className="px-4 py-10 text-center text-xs text-[#616161]">
                  No audit events match the active filters.
                </td>
              </tr>
            ) : (
              events.map((evt) => (
                <tr
                  key={evt.event_id}
                  onClick={() => onInspectEvent(evt)}
                  className="cursor-pointer hover:bg-[#F5F9FE]"
                >
                  <td className="whitespace-nowrap px-4 py-2 font-mono text-[11px] text-[#616161]">
                    {formatTimestamp(evt.timestamp)}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-[#0F6CBD]">
                    {evt.correlation_id}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] font-medium text-[#242424]">
                    {evt.event_type}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2">
                    <span className="font-mono text-[11px] text-[#424242]">{evt.actor_type}</span>
                  </td>
                  <td className="px-3 py-2">
                    <Badge tone={auditStatusTone(evt.status)}>{evt.status}</Badge>
                  </td>
                  <td className="px-3 py-2">
                    {evt.cache_status ? (
                      <Badge tone={evt.cache_status === "HIT" ? "blue" : "amber"}>
                        {evt.cache_status}
                      </Badge>
                    ) : (
                      <span className="text-[#9CA3AF]">—</span>
                    )}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-[#616161]">
                    {evt.file_name ? (
                      <span title={evt.file_sha256 ?? undefined}>
                        {evt.file_name} ({shortHash(evt.file_sha256, 8)})
                      </span>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-[#424242]">
                    {evt.rule_code ?? "—"}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
