import { useEffect, useState, type FormEvent } from "react";
import { RefreshCw, Save, Zap } from "lucide-react";
import type { ClientRule, ClientRuleUpdate, GlobalRules, GlobalRulesUpdate } from "../types/api";
import { Badge } from "../components/StatusBadge";

interface RulesBackofficeViewProps {
  globalRules: GlobalRules | null;
  clients: ClientRule[];
  busy: boolean;
  onSaveGlobal: (payload: GlobalRulesUpdate) => Promise<boolean>;
  onSaveClient: (clientId: string, payload: ClientRuleUpdate) => Promise<boolean>;
  onReEvaluate: () => Promise<void>;
}

function parseFiniteNumber(raw: string): number | null {
  const trimmed = raw.trim();
  if (trimmed === "") return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

export function RulesBackofficeView({
  globalRules,
  clients,
  busy,
  onSaveGlobal,
  onSaveClient,
  onReEvaluate
}: RulesBackofficeViewProps) {
  const [maxShrink, setMaxShrink] = useState("10");
  const [minConf, setMinConf] = useState("0.9");
  const [defaultLimit, setDefaultLimit] = useState("300.00");
  const [dirtyHint, setDirtyHint] = useState(false);

  useEffect(() => {
    if (!globalRules) return;
    setMaxShrink(String(globalRules.max_auto_shrinkage_pct));
    setMinConf(String(globalRules.min_ai_confidence));
    setDefaultLimit(globalRules.default_auto_approval_limit_eur);
  }, [globalRules]);

  const parsedMaxShrink = parseFiniteNumber(maxShrink);
  const parsedMinConf = parseFiniteNumber(minConf);
  const globalValid =
    parsedMaxShrink !== null &&
    parsedMaxShrink > 0 &&
    parsedMaxShrink <= 100 &&
    parsedMinConf !== null &&
    parsedMinConf >= 0 &&
    parsedMinConf <= 1 &&
    defaultLimit.trim().length > 0;

  async function handleGlobalSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!globalValid || parsedMaxShrink === null || parsedMinConf === null) return;
    const saved = await onSaveGlobal({
      max_auto_shrinkage_pct: parsedMaxShrink,
      min_ai_confidence: parsedMinConf,
      default_auto_approval_limit_eur: defaultLimit.trim()
    });
    if (saved) {
      setDirtyHint(true);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-[#242424]">Client Rules &amp; Policy Backoffice</h1>
          <p className="text-xs text-[#616161]">
            Parameters persist in SQLite and execute inside Python (<span className="font-mono text-[#242424]">Decimal</span>). Every edit appends a <span className="font-mono text-[#242424]">RULE_UPDATED</span> audit event with before/after diff.
          </p>
        </div>
        <button
          type="button"
          disabled={busy}
          onClick={async () => {
            await onReEvaluate();
            setDirtyHint(false);
          }}
          className="inline-flex items-center gap-1.5 rounded bg-[#0F6CBD] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#115EA3] disabled:opacity-60"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
          Re-evaluate Batch (0 LLM Tokens)
        </button>
      </div>

      {dirtyHint && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-[#CFE4FA] bg-[#EBF3FC] px-4 py-2.5 text-xs text-[#115EA3]">
          <span className="inline-flex items-center gap-2 font-medium">
            <Zap className="h-4 w-4" />
            Policy rules updated. Click &ldquo;Re-evaluate Batch (0 LLM Tokens)&rdquo; to recompute decisions from cached extractions.
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              await onReEvaluate();
              setDirtyHint(false);
            }}
            className="rounded bg-[#0F6CBD] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#115EA3]"
          >
            Run Now
          </button>
        </div>
      )}

      {/* Global defaults */}
      <form
        onSubmit={(e) => void handleGlobalSubmit(e)}
        className="rounded border border-[#E0E0E0] bg-white p-4"
      >
        <div className="flex items-center justify-between border-b border-[#EBEBEB] pb-2.5">
          <h2 className="text-sm font-semibold text-[#242424]">Global Engine Defaults</h2>
          <Badge tone="slate">INV-01 · INV-09 · INV-10</Badge>
        </div>
        <div className="mt-3 grid grid-cols-1 gap-4 sm:grid-cols-3">
          <label className="block text-xs">
            <span className="font-medium text-[#424242]">Max Auto Shrinkage (%)</span>
            <input
              type="number"
              step="0.1"
              min="0.1"
              max="100"
              value={maxShrink}
              onChange={(e) => setMaxShrink(e.target.value)}
              className="mt-1 w-full rounded border border-[#E0E0E0] px-2.5 py-1.5 font-mono text-xs text-[#242424] focus:border-[#0F6CBD] focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-[#424242]">Min AI Confidence (0–1)</span>
            <input
              type="number"
              step="0.01"
              min="0"
              max="1"
              value={minConf}
              onChange={(e) => setMinConf(e.target.value)}
              className="mt-1 w-full rounded border border-[#E0E0E0] px-2.5 py-1.5 font-mono text-xs text-[#242424] focus:border-[#0F6CBD] focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-[#424242]">Global Auto-Approval Cap (EUR)</span>
            <input
              type="text"
              value={defaultLimit}
              onChange={(e) => setDefaultLimit(e.target.value)}
              className="mt-1 w-full rounded border border-[#E0E0E0] px-2.5 py-1.5 font-mono text-xs text-[#242424] focus:border-[#0F6CBD] focus:outline-none"
            />
          </label>
        </div>
        <div className="mt-3 flex justify-end">
          <button
            type="submit"
            disabled={busy || !globalValid}
            className="inline-flex items-center gap-1.5 rounded border border-[#E0E0E0] bg-white px-3 py-1.5 text-xs font-semibold text-[#242424] hover:bg-slate-50 disabled:opacity-60"
          >
            <Save className="h-3.5 w-3.5" />
            Save Global Rules
          </button>
        </div>
      </form>

      {/* Client contractual rules */}
      <section className="rounded border border-[#E0E0E0] bg-white">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E0E0E0] px-4 py-2.5">
          <h2 className="text-sm font-semibold text-[#242424]">Client Contractual Matrix</h2>
          <span className="text-[11px] text-[#616161]">
            Try lowering <span className="font-mono text-[#242424]">CLI-101</span> limit from{" "}
            <span className="font-mono">300.00</span> to <span className="font-mono">100.00</span> and re-evaluating to flip CLM-03.
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-[#E0E0E0] bg-[#FAF9F8] text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                <th className="px-4 py-2">Client</th>
                <th className="px-3 py-2">Country</th>
                <th className="px-3 py-2">Tolerance (%)</th>
                <th className="px-3 py-2">Max Window (Days)</th>
                <th className="px-3 py-2">Accepts Credit Note</th>
                <th className="px-3 py-2">Auto Limit (EUR)</th>
                <th className="px-3 py-2 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#F0F0F0]">
              {clients.map((client) => (
                <ClientRuleRow
                  key={client.client_id}
                  client={client}
                  busy={busy}
                  onSave={async (payload) => {
                    const saved = await onSaveClient(client.client_id, payload);
                    if (saved) {
                      setDirtyHint(true);
                    }
                  }}
                />
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function ClientRuleRow({
  client,
  busy,
  onSave
}: {
  client: ClientRule;
  busy: boolean;
  onSave: (payload: ClientRuleUpdate) => Promise<void>;
}) {
  const [tolerance, setTolerance] = useState(String(client.shrinkage_tolerance_pct));
  const [days, setDays] = useState(String(client.max_claim_days));
  const [creditNote, setCreditNote] = useState(client.accepts_credit_note);
  const [limitEur, setLimitEur] = useState(client.auto_approval_limit_eur);

  useEffect(() => {
    setTolerance(String(client.shrinkage_tolerance_pct));
    setDays(String(client.max_claim_days));
    setCreditNote(client.accepts_credit_note);
    setLimitEur(client.auto_approval_limit_eur);
  }, [client]);

  const parsedTolerance = parseFiniteNumber(tolerance);
  const parsedDays = parseFiniteNumber(days);
  const inputsValid =
    parsedTolerance !== null &&
    parsedTolerance >= 0 &&
    parsedTolerance <= 100 &&
    parsedDays !== null &&
    Number.isInteger(parsedDays) &&
    parsedDays >= 1 &&
    parsedDays <= 365 &&
    limitEur.trim().length > 0;

  const modified =
    inputsValid &&
    (parsedTolerance !== client.shrinkage_tolerance_pct ||
      parsedDays !== client.max_claim_days ||
      creditNote !== client.accepts_credit_note ||
      limitEur.trim() !== client.auto_approval_limit_eur);

  return (
    <tr className="hover:bg-[#FAF9F8]">
      <td className="px-4 py-2">
        <p className="font-mono text-[11px] font-semibold text-[#242424]">{client.client_id}</p>
        <p className="text-[11px] text-[#616161]">{client.client_name}</p>
      </td>
      <td className="px-3 py-2 font-mono text-[11px] text-[#616161]">{client.country}</td>
      <td className="px-3 py-2">
        <input
          type="number"
          step="0.1"
          min="0"
          max="100"
          value={tolerance}
          onChange={(e) => setTolerance(e.target.value)}
          className="w-20 rounded border border-[#E0E0E0] px-2 py-1 font-mono text-xs text-[#242424] focus:border-[#0F6CBD] focus:outline-none"
          aria-label={`${client.client_id} shrinkage tolerance`}
        />
      </td>
      <td className="px-3 py-2">
        <input
          type="number"
          step="1"
          min="1"
          max="365"
          value={days}
          onChange={(e) => setDays(e.target.value)}
          className="w-20 rounded border border-[#E0E0E0] px-2 py-1 font-mono text-xs text-[#242424] focus:border-[#0F6CBD] focus:outline-none"
          aria-label={`${client.client_id} max claim days`}
        />
      </td>
      <td className="px-3 py-2">
        <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs">
          <input
            type="checkbox"
            checked={creditNote}
            onChange={(e) => setCreditNote(e.target.checked)}
            className="h-3.5 w-3.5 rounded border-slate-300 text-[#0F6CBD]"
          />
          <span className="text-[#424242]">{creditNote ? "Yes" : "No (Void/Reissue)"}</span>
        </label>
      </td>
      <td className="px-3 py-2">
        <input
          type="text"
          value={limitEur}
          onChange={(e) => setLimitEur(e.target.value)}
          className="w-24 rounded border border-[#E0E0E0] px-2 py-1 font-mono text-xs text-[#242424] focus:border-[#0F6CBD] focus:outline-none"
          aria-label={`${client.client_id} auto approval limit`}
        />
      </td>
      <td className="px-3 py-2 text-right">
        <button
          type="button"
          disabled={busy || !modified}
          onClick={() => {
            if (!inputsValid || parsedTolerance === null || parsedDays === null) return;
            void onSave({
              shrinkage_tolerance_pct: parsedTolerance,
              max_claim_days: parsedDays,
              accepts_credit_note: creditNote,
              auto_approval_limit_eur: limitEur.trim()
            });
          }}
          className="inline-flex items-center gap-1 rounded border border-[#E0E0E0] bg-white px-2.5 py-1 text-xs font-semibold text-[#242424] hover:bg-slate-50 disabled:opacity-40"
        >
          <Save className="h-3 w-3" />
          Save
        </button>
      </td>
    </tr>
  );
}
