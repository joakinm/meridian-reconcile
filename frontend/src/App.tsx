import { useCallback, useEffect, useState, type ReactNode } from "react";
import {
  Activity,
  Bell,
  Database,
  FolderOpen,
  Layers,
  LayoutDashboard,
  RefreshCw,
  ScrollText,
  ShieldAlert,
  SlidersHorizontal
} from "lucide-react";
import { api } from "./api/client";
import type {
  AuditLogEvent,
  ClaimFileRecord,
  ClaimLine,
  ClientRule,
  ClientRuleUpdate,
  DrawerPayload,
  GlobalRules,
  GlobalRulesUpdate,
  HealthResponse,
  HitlAction,
  OverviewMetrics,
  RiskPattern,
  ToastMessage,
  UploadResultItem,
  ViewId
} from "./types/api";
import { FlyoutDrawer } from "./components/FlyoutDrawer";
import { ToastStack } from "./components/ToastStack";
import { OverviewView } from "./views/OverviewView";
import { ClaimsIngestView } from "./views/ClaimsIngestView";
import { HitlQueueView } from "./views/HitlQueueView";
import { AuditLogsView } from "./views/AuditLogsView";
import { RiskPatternsView } from "./views/RiskPatternsView";
import { RulesBackofficeView } from "./views/RulesBackofficeView";

const REVIEWER_ID = "backoffice.ops@meridianfresh.com";

export function App() {
  const [activeView, setActiveView] = useState<ViewId>("overview");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [backendError, setBackendError] = useState<string | null>(null);

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [overview, setOverview] = useState<OverviewMetrics | null>(null);
  const [files, setFiles] = useState<ClaimFileRecord[]>([]);
  const [lines, setLines] = useState<ClaimLine[]>([]);
  const [hitlItems, setHitlItems] = useState<ClaimLine[]>([]);
  const [globalRules, setGlobalRules] = useState<GlobalRules | null>(null);
  const [clients, setClients] = useState<ClientRule[]>([]);
  const [patterns, setPatterns] = useState<RiskPattern[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditLogEvent[]>([]);
  const [auditTotal, setAuditTotal] = useState(0);

  // Audit filters
  const [actorFilter, setActorFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [correlationFilter, setCorrelationFilter] = useState("");

  // Flyout Drawer & Toasts
  const [drawerPayload, setDrawerPayload] = useState<DrawerPayload | null>(null);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  const pushToast = useCallback((tone: ToastMessage["tone"], title: string, description?: string) => {
    const id = `${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
    setToasts((prev) => [...prev.slice(-3), { id, tone, title, description }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, 4500);
  }, []);

  const refreshAudit = useCallback(
    async (overrides?: { actor?: string; status?: string; corr?: string }) => {
      const actor = overrides?.actor ?? actorFilter;
      const status = overrides?.status ?? statusFilter;
      const corr = overrides?.corr ?? correlationFilter;
      const res = await api.getAuditLogs({
        actor_type: actor || undefined,
        status: status || undefined,
        correlation_id: corr.trim() || undefined,
        limit: 200
      });
      setAuditEvents(res.events);
      setAuditTotal(res.total);
    },
    [actorFilter, statusFilter, correlationFilter]
  );

  const refreshAll = useCallback(async () => {
    try {
      const [h, ov, fl, ln, hitl, rl, pt] = await Promise.all([
        api.getHealth(),
        api.getOverview(),
        api.listFiles(),
        api.listClaimLines(),
        api.listClaimLines({ decision: "HUMAN_REVIEW" }),
        api.getRules(),
        api.getPatterns()
      ]);
      setHealth(h);
      setOverview(ov);
      setFiles(fl.files);
      setLines(ln.lines);
      setHitlItems(hitl.lines);
      setGlobalRules(rl.global_rules);
      setClients(rl.clients);
      setPatterns(pt.patterns);
      await refreshAudit();
      setBackendError(null);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to connect to API";
      setBackendError(msg);
    } finally {
      setLoading(false);
    }
  }, [refreshAudit]);

  useEffect(() => {
    void refreshAll();
    // Initial workspace hydration only; audit filter changes use debounced effect below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (loading) return;
    const timer = window.setTimeout(() => {
      void refreshAudit();
    }, 200);
    return () => window.clearTimeout(timer);
  }, [actorFilter, statusFilter, correlationFilter, loading, refreshAudit]);

  async function handleProcess(
    options: { file_names?: string[]; force_re_evaluate?: boolean } = {}
  ): Promise<boolean> {
    setBusy(true);
    try {
      const res = await api.processFiles(options);
      await refreshAll();
      if (res.errors.length > 0) {
        pushToast(
          "warning",
          `Processed with ${res.errors.length} extraction warning(s)`,
          res.errors[0].error
        );
      } else if (res.status === "SKIPPED_ALREADY_PROCESSED") {
        pushToast(
          "warning",
          "Duplicate files skipped (INV-02)",
          `${res.skipped_duplicates.length} file(s) matched existing SHA-256 hashes.`
        );
      } else {
        pushToast(
          "success",
          options.force_re_evaluate ? "Batch re-evaluated (0 LLM tokens)" : "Batch processing completed",
          `${res.files_processed} file(s), ${res.lines_evaluated} line(s), ${res.cache_hits} cache hits, ${res.llm_calls} LLM calls.`
        );
      }
      return true;
    } catch (err) {
      pushToast("error", "Processing failed", err instanceof Error ? err.message : String(err));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function handleUpload(selected: File[]): Promise<UploadResultItem[]> {
    setBusy(true);
    try {
      const res = await api.uploadFiles(selected);
      await refreshAll();
      const dupCount = res.uploaded.filter((u) => u.duplicate).length;
      if (dupCount > 0) {
        pushToast(
          "warning",
          `${dupCount} duplicate upload(s) blocked`,
          "INV-02 SHA-256 guard prevented re-ingestion and recorded an audit event."
        );
      } else {
        pushToast("success", `${res.uploaded.length} file(s) staged`, "Ready to process from Source Inbox.");
      }
      return res.uploaded;
    } catch (err) {
      pushToast("error", "Upload rejected", err instanceof Error ? err.message : String(err));
      return [];
    } finally {
      setBusy(false);
    }
  }

  async function handleResolveHitl(
    lineId: string,
    payload: { action: HitlAction; note?: string; confirmed_delivery_note_id?: string }
  ) {
    try {
      const res = await api.resolveHitl(lineId, {
        ...payload,
        reviewer_id: REVIEWER_ID
      });
      await refreshAll();
      pushToast(
        payload.action === "HOLD" ? "info" : "success",
        `Ticket ${res.line.hitl_status}`,
        res.audit_event.summary
      );
    } catch (err) {
      pushToast("error", "HITL action failed", err instanceof Error ? err.message : String(err));
    }
  }

  async function handleSaveGlobal(payload: GlobalRulesUpdate): Promise<boolean> {
    setBusy(true);
    try {
      await api.updateGlobalRules(payload);
      await refreshAll();
      pushToast("success", "Global rules updated", "Logged RULE_UPDATED event with before/after diff.");
      return true;
    } catch (err) {
      pushToast("error", "Failed to save global rules", err instanceof Error ? err.message : String(err));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveClient(clientId: string, payload: ClientRuleUpdate): Promise<boolean> {
    setBusy(true);
    try {
      await api.updateClientRule(clientId, payload);
      await refreshAll();
      pushToast(
        "success",
        `Rules saved for ${clientId}`,
        "Logged RULE_UPDATED event. Re-evaluate batch to apply at 0 tokens."
      );
      return true;
    } catch (err) {
      pushToast("error", `Failed to update ${clientId}`, err instanceof Error ? err.message : String(err));
      return false;
    } finally {
      setBusy(false);
    }
  }

  function inspectAuditEvent(event: AuditLogEvent) {
    const linkedLine = event.line_id ? lines.find((l) => l.line_id === event.line_id) : undefined;
    setDrawerPayload({ kind: "audit", event, linkedLine });
  }

  async function inspectClaimLine(line: ClaimLine) {
    const extractionEvent = auditEvents.find(
      (evt) => evt.event_type === "DOCUMENT_EXTRACTED" && evt.file_sha256 === line.file_sha256
    );
    const immediateRawText =
      typeof extractionEvent?.details.raw_document_text === "string"
        ? extractionEvent.details.raw_document_text
        : undefined;
    setDrawerPayload({ kind: "line", line, rawText: immediateRawText });

    if (immediateRawText !== undefined || !line.file_sha256) {
      return;
    }

    try {
      const res = await api.getAuditLogs({
        actor_type: "AI_ENGINE",
        file_sha256: line.file_sha256,
        limit: 20
      });
      const fetchedEvent = res.events.find(
        (evt) => evt.event_type === "DOCUMENT_EXTRACTED" && evt.file_sha256 === line.file_sha256
      );
      const fetchedRawText =
        typeof fetchedEvent?.details.raw_document_text === "string"
          ? fetchedEvent.details.raw_document_text
          : undefined;
      if (fetchedRawText !== undefined) {
        setDrawerPayload((curr) =>
          curr && curr.kind === "line" && curr.line.line_id === line.line_id
            ? { kind: "line", line: curr.line, rawText: fetchedRawText }
            : curr
        );
      }
    } catch {
      // Non-blocking fallback when unfiltered audit log fetch fails
    }
  }

  const pendingHitlCount = overview?.pending_hitl_count ?? health?.pending_hitl_count ?? 0;

  return (
    <div className="flex min-h-screen flex-col bg-[#F5F5F5]">
      {/* Top Entra ID Command Bar */}
      <header className="sticky top-0 z-30 flex h-12 items-center justify-between border-b border-[#E0E0E0] bg-white px-4">
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex h-7 w-7 items-center justify-center rounded bg-[#0F6CBD] text-white shrink-0">
            <Layers className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="truncate text-sm font-semibold text-[#242424]">
                Meridian Reconcile
              </span>
              <span className="hidden text-xs text-[#616161] sm:inline">
                | Governance &amp; Audit Console
              </span>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2.5">
          {health && (
            <span
              className={`hidden items-center gap-1.5 rounded-sm border px-2 py-0.5 font-mono text-[11px] font-medium md:inline-flex ${
                health.llm_mode === "live_with_cache"
                  ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                  : "border-[#CFE4FA] bg-[#EBF3FC] text-[#0F6CBD]"
              }`}
            >
              <Database className="h-3 w-3" />
              {health.llm_mode === "live_with_cache" ? "LIVE + CACHE" : "REPLAY ONLY (0€)"}
            </span>
          )}

          <button
            type="button"
            onClick={() => setActiveView("hitl")}
            className="relative rounded p-1.5 text-[#424242] hover:bg-slate-100"
            aria-label="Open HITL exception queue"
          >
            <Bell className="h-4 w-4" />
            {pendingHitlCount > 0 && (
              <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-amber-600 px-1 text-[10px] font-bold text-white">
                {pendingHitlCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => void refreshAll()}
            className="rounded p-1.5 text-[#424242] hover:bg-slate-100"
            aria-label="Refresh workspace"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          </button>

          <div className="hidden items-center gap-2 border-l border-[#E0E0E0] pl-2.5 sm:flex">
            <div className="flex h-6 w-6 items-center justify-center rounded-full bg-slate-800 text-[10px] font-semibold text-white">
              BO
            </div>
            <span className="text-[11px] font-medium text-[#424242] max-w-[170px] truncate">
              {REVIEWER_ID}
            </span>
          </div>
        </div>
      </header>

      <div className="flex flex-1 min-h-0 flex-col md:flex-row">
        {/* Left Navigation Blade */}
        <nav
          aria-label="Primary navigation"
          className="flex shrink-0 flex-row gap-1 overflow-x-auto border-b border-[#E0E0E0] bg-white p-2 md:w-56 md:flex-col md:border-b-0 md:border-r md:p-3"
        >
          <NavSection title="Monitoring">
            <NavItem
              active={activeView === "overview"}
              icon={<LayoutDashboard className="h-4 w-4" />}
              label="Overview"
              onClick={() => setActiveView("overview")}
            />
            <NavItem
              active={activeView === "audit"}
              icon={<ScrollText className="h-4 w-4" />}
              label="Audit Logs"
              badge={auditTotal > 0 ? String(auditTotal) : undefined}
              onClick={() => setActiveView("audit")}
            />
            <NavItem
              active={activeView === "risk"}
              icon={<ShieldAlert className="h-4 w-4" />}
              label="Risk Detections"
              badge={patterns.length > 0 ? String(patterns.length) : undefined}
              badgeTone="rose"
              onClick={() => setActiveView("risk")}
            />
          </NavSection>

          <NavSection title="Operations">
            <NavItem
              active={activeView === "claims"}
              icon={<FolderOpen className="h-4 w-4" />}
              label="Claims & Ingest"
              badge={files.length > 0 ? String(files.length) : undefined}
              onClick={() => setActiveView("claims")}
            />
            <NavItem
              active={activeView === "hitl"}
              icon={<Activity className="h-4 w-4" />}
              label="HITL Queue"
              badge={pendingHitlCount > 0 ? String(pendingHitlCount) : undefined}
              badgeTone="amber"
              onClick={() => setActiveView("hitl")}
            />
          </NavSection>

          <NavSection title="Governance">
            <NavItem
              active={activeView === "rules"}
              icon={<SlidersHorizontal className="h-4 w-4" />}
              label="Client Rules"
              onClick={() => setActiveView("rules")}
            />
          </NavSection>
        </nav>

        {/* Main Content Area */}
        <main className="flex-1 overflow-y-auto p-4 md:p-5">
          {backendError && (
            <div className="mb-4 rounded border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
              <p className="font-semibold">Backend API unreachable</p>
              <p className="mt-0.5">
                {backendError}. Ensure FastAPI is running on <span className="font-mono">http://127.0.0.1:8000</span>.
              </p>
            </div>
          )}

          {loading ? (
            <div className="rounded border border-[#E0E0E0] bg-white p-8 text-center text-xs text-[#616161]">
              Connecting to Meridian Reconcile API...
            </div>
          ) : activeView === "overview" ? (
            <OverviewView
              overview={overview}
              patterns={patterns}
              recentLogs={auditEvents}
              busy={busy}
              onProcessSeed={() => void handleProcess({ force_re_evaluate: false })}
              onReEvaluate={() => void handleProcess({ force_re_evaluate: true })}
              onNavigate={setActiveView}
              onInspectAudit={inspectAuditEvent}
            />
          ) : activeView === "claims" ? (
            <ClaimsIngestView
              files={files}
              lines={lines}
              busy={busy}
              onUpload={handleUpload}
              onProcess={handleProcess}
              onInspectLine={inspectClaimLine}
            />
          ) : activeView === "hitl" ? (
            <HitlQueueView
              items={hitlItems}
              reviewerId={REVIEWER_ID}
              onResolve={handleResolveHitl}
              onInspectLine={inspectClaimLine}
            />
          ) : activeView === "audit" ? (
            <AuditLogsView
              events={auditEvents}
              total={auditTotal}
              actorFilter={actorFilter}
              statusFilter={statusFilter}
              correlationFilter={correlationFilter}
              busy={busy}
              onActorChange={(v) => setActorFilter(v)}
              onStatusChange={(v) => setStatusFilter(v)}
              onCorrelationChange={(v) => setCorrelationFilter(v)}
              onRefresh={() => void refreshAudit()}
              onInspectEvent={inspectAuditEvent}
            />
          ) : activeView === "risk" ? (
            <RiskPatternsView
              patterns={patterns}
              lines={lines}
              onInspectLine={inspectClaimLine}
            />
          ) : (
            <RulesBackofficeView
              globalRules={globalRules}
              clients={clients}
              busy={busy}
              onSaveGlobal={handleSaveGlobal}
              onSaveClient={handleSaveClient}
              onReEvaluate={async () => {
                await handleProcess({ force_re_evaluate: true });
              }}
            />
          )}
        </main>
      </div>

      <FlyoutDrawer
        payload={drawerPayload}
        onClose={() => setDrawerPayload(null)}
        onFilterCorrelation={(corr) => {
          setCorrelationFilter(corr);
          setActiveView("audit");
        }}
      />

      <ToastStack
        toasts={toasts}
        onDismiss={(id) => setToasts((prev) => prev.filter((item) => item.id !== id))}
      />
    </div>
  );
}

function NavSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex flex-row gap-1 md:mb-3 md:flex-col md:gap-0.5">
      <p className="hidden px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-wider text-[#616161] md:block">
        {title}
      </p>
      {children}
    </div>
  );
}

function NavItem({
  active,
  icon,
  label,
  badge,
  badgeTone = "slate",
  onClick
}: {
  active: boolean;
  icon: ReactNode;
  label: string;
  badge?: string;
  badgeTone?: "slate" | "amber" | "rose";
  onClick: () => void;
}) {
  const badgeClasses =
    badgeTone === "amber"
      ? "bg-amber-100 text-amber-800"
      : badgeTone === "rose"
        ? "bg-rose-100 text-rose-800"
        : "bg-slate-100 text-slate-700";

  return (
    <button
      type="button"
      onClick={onClick}
      className={`group relative flex items-center justify-between gap-2 whitespace-nowrap rounded-sm px-2.5 py-2 text-xs transition-colors md:w-full ${
        active
          ? "bg-[#EBF3FC] font-semibold text-[#0F6CBD]"
          : "font-medium text-[#424242] hover:bg-slate-100 hover:text-[#242424]"
      }`}
    >
      {active && (
        <span className="hidden h-5 w-0.5 rounded-full bg-[#0F6CBD] md:block md:absolute md:left-0" />
      )}
      <span className="inline-flex items-center gap-2">
        {icon}
        <span>{label}</span>
      </span>
      {badge && (
        <span className={`rounded-full px-1.5 py-0.5 font-mono text-[10px] font-semibold ${badgeClasses}`}>
          {badge}
        </span>
      )}
    </button>
  );
}
