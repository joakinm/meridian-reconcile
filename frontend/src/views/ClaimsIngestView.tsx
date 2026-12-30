import { useMemo, useRef, useState } from "react";
import {
  Check,
  Copy,
  FileSpreadsheet,
  FileText,
  Mail,
  Play,
  RefreshCw,
  Upload
} from "lucide-react";
import type { ClaimFileRecord, ClaimLine, UploadResultItem } from "../types/api";
import { formatBytes, formatEurDisplay, shortHash } from "../utils/format";
import { Badge, decisionTone, hitlStatusTone } from "../components/StatusBadge";

interface ClaimsIngestViewProps {
  files: ClaimFileRecord[];
  lines: ClaimLine[];
  busy: boolean;
  onUpload: (selected: File[]) => Promise<UploadResultItem[]>;
  onProcess: (options: { file_names?: string[]; force_re_evaluate?: boolean }) => Promise<boolean>;
  onInspectLine: (line: ClaimLine) => void;
}

export function ClaimsIngestView({
  files,
  lines,
  busy,
  onUpload,
  onProcess,
  onInspectLine
}: ClaimsIngestViewProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [selectedNames, setSelectedNames] = useState<string[]>([]);
  const [lastUploads, setLastUploads] = useState<UploadResultItem[]>([]);
  const [decisionFilter, setDecisionFilter] = useState<string>("ALL");
  const [clientFilter, setClientFilter] = useState<string>("ALL");
  const [copiedSha, setCopiedSha] = useState<string | null>(null);

  const clientIds = useMemo(
    () => Array.from(new Set(lines.map((l) => l.client_id))).sort(),
    [lines]
  );

  const filteredLines = useMemo(
    () =>
      lines.filter((line) => {
        if (decisionFilter !== "ALL" && line.decision !== decisionFilter) return false;
        if (clientFilter !== "ALL" && line.client_id !== clientFilter) return false;
        return true;
      }),
    [lines, decisionFilter, clientFilter]
  );

  function toggleFile(name: string) {
    setSelectedNames((prev) =>
      prev.includes(name) ? prev.filter((item) => item !== name) : [...prev, name]
    );
  }

  async function handleFileList(fileList: FileList | null) {
    if (!fileList || fileList.length === 0) return;
    const arr = Array.from(fileList);
    const result = await onUpload(arr);
    setLastUploads(result);
    if (inputRef.current) inputRef.current.value = "";
  }

  async function copySha(sha: string) {
    try {
      await navigator.clipboard.writeText(sha);
      setCopiedSha(sha);
      window.setTimeout(() => setCopiedSha(null), 1400);
    } catch {
      // Ignore clipboard failures
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-[#242424]">Claims &amp; Ingest</h1>
          <p className="text-xs text-[#616161]">
            Upload new documents or run the seed inbox through SHA-256 deduplication and deterministic evaluation.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busy || selectedNames.length === 0}
            onClick={async () => {
              const ok = await onProcess({ file_names: selectedNames, force_re_evaluate: false });
              if (ok) {
                setSelectedNames([]);
              }
            }}
            className="inline-flex items-center gap-1.5 rounded border border-[#E0E0E0] bg-white px-3 py-1.5 text-xs font-semibold text-[#242424] hover:bg-slate-50 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            Process Selected ({selectedNames.length})
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void onProcess({ force_re_evaluate: false })}
            className="inline-flex items-center gap-1.5 rounded bg-[#0F6CBD] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#115EA3] disabled:opacity-60"
          >
            <Play className="h-3.5 w-3.5" />
            Process Unprocessed
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void onProcess({ force_re_evaluate: true })}
            className="inline-flex items-center gap-1.5 rounded border border-[#CFE4FA] bg-[#EBF3FC] px-3 py-1.5 text-xs font-semibold text-[#0F6CBD] hover:bg-[#DCEAF9] disabled:opacity-60"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
            Re-evaluate All (0 Tokens)
          </button>
        </div>
      </div>

      {/* Dropzone */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          void handleFileList(e.dataTransfer.files);
        }}
        className={`flex flex-col items-center justify-center rounded border-2 border-dashed p-5 text-center transition-colors ${
          dragging
            ? "border-[#0F6CBD] bg-[#EBF3FC]"
            : "border-[#CBD5E1] bg-white hover:border-[#0F6CBD]/60"
        }`}
      >
        <Upload className="h-5 w-5 text-[#0F6CBD]" />
        <p className="mt-2 text-xs font-semibold text-[#242424]">
          Drop claim files here (.pdf, .xlsx, .eml, .txt)
        </p>
        <p className="mt-0.5 text-[11px] text-[#616161]">
          Re-uploading an already processed file triggers the INV-02 SHA-256 duplicate block and logs an audit event.
        </p>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept=".pdf,.xlsx,.eml,.txt"
          className="hidden"
          onChange={(e) => void handleFileList(e.target.files)}
        />
        <button
          type="button"
          disabled={busy}
          onClick={() => inputRef.current?.click()}
          className="mt-3 rounded border border-[#E0E0E0] bg-white px-3 py-1.5 text-xs font-semibold text-[#242424] hover:bg-slate-50"
        >
          Select Files
        </button>

        {lastUploads.length > 0 && (
          <div className="mt-3 w-full max-w-2xl space-y-1.5 text-left">
            {lastUploads.map((item) => (
              <div
                key={`${item.file_name}-${item.sha256}`}
                className={`flex flex-wrap items-center justify-between gap-2 rounded border px-3 py-1.5 text-xs ${
                  item.duplicate
                    ? "border-rose-200 bg-rose-50 text-rose-800"
                    : "border-emerald-200 bg-emerald-50 text-emerald-800"
                }`}
              >
                <span className="font-medium truncate">
                  {item.file_name} — {item.duplicate ? `Blocked duplicate of ${item.original_file_name}` : "Ready for processing"}
                </span>
                <span className="font-mono text-[11px]">{shortHash(item.sha256, 12)}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* File Inventory Table */}
      <section className="rounded border border-[#E0E0E0] bg-white">
        <div className="flex items-center justify-between border-b border-[#E0E0E0] px-4 py-2.5">
          <h2 className="text-sm font-semibold text-[#242424]">Source Inbox ({files.length})</h2>
          {selectedNames.length > 0 && (
            <button
              type="button"
              onClick={() => setSelectedNames([])}
              className="text-xs font-medium text-[#0F6CBD] hover:underline"
            >
              Clear selection
            </button>
          )}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-[#E0E0E0] bg-[#FAF9F8] text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                <th className="w-10 px-4 py-2">Sel</th>
                <th className="px-3 py-2">File</th>
                <th className="px-3 py-2">Source</th>
                <th className="px-3 py-2 text-right">Size</th>
                <th className="px-3 py-2">SHA-256</th>
                <th className="px-3 py-2">Cache</th>
                <th className="px-3 py-2">Status</th>
                <th className="px-3 py-2 text-right">Lines</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#F0F0F0]">
              {files.map((file) => (
                <tr key={`${file.source_type}-${file.file_name}`} className="hover:bg-[#FAF9F8]">
                  <td className="px-4 py-2">
                    <input
                      type="checkbox"
                      checked={selectedNames.includes(file.file_name)}
                      onChange={() => toggleFile(file.file_name)}
                      className="h-3.5 w-3.5 rounded border-slate-300 text-[#0F6CBD] focus:ring-[#0F6CBD]"
                      aria-label={`Select ${file.file_name}`}
                    />
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex items-center gap-2 font-mono text-[11px] font-medium text-[#242424]">
                      <FileIcon ext={file.extension} />
                      <span>{file.file_name}</span>
                    </div>
                  </td>
                  <td className="px-3 py-2">
                    <Badge tone={file.source_type === "SEED" ? "slate" : "blue"}>
                      {file.source_type}
                    </Badge>
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums text-[11px] text-[#616161]">
                    {formatBytes(file.size_bytes)}
                  </td>
                  <td className="px-3 py-2">
                    <button
                      type="button"
                      onClick={() => void copySha(file.sha256)}
                      className="inline-flex items-center gap-1 font-mono text-[11px] text-[#616161] hover:text-[#242424]"
                      title={file.sha256}
                    >
                      {shortHash(file.sha256, 10)}
                      {copiedSha === file.sha256 ? (
                        <Check className="h-3 w-3 text-emerald-600" />
                      ) : (
                        <Copy className="h-3 w-3" />
                      )}
                    </button>
                  </td>
                  <td className="px-3 py-2">
                    <Badge tone={file.is_cached ? "emerald" : "amber"}>
                      {file.is_cached ? "CACHED" : "LIVE REQ"}
                    </Badge>
                  </td>
                  <td className="px-3 py-2">
                    <Badge
                      tone={
                        file.status === "PROCESSED"
                          ? "emerald"
                          : file.status === "READY"
                            ? "blue"
                            : "slate"
                      }
                    >
                      {file.status}
                    </Badge>
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums text-[#242424]">
                    {file.claim_lines_count}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Reconciled Claim Lines Table */}
      <section className="rounded border border-[#E0E0E0] bg-white">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E0E0E0] px-4 py-2.5">
          <h2 className="text-sm font-semibold text-[#242424]">
            Reconciled Claim Lines ({filteredLines.length})
          </h2>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={decisionFilter}
              onChange={(e) => setDecisionFilter(e.target.value)}
              className="rounded border border-[#E0E0E0] bg-white px-2 py-1 text-xs text-[#242424]"
              aria-label="Filter by decision"
            >
              <option value="ALL">All Decisions</option>
              <option value="AUTO_APPROVED">AUTO_APPROVED</option>
              <option value="AUTO_REJECTED">AUTO_REJECTED</option>
              <option value="HUMAN_REVIEW">HUMAN_REVIEW</option>
            </select>
            <select
              value={clientFilter}
              onChange={(e) => setClientFilter(e.target.value)}
              className="rounded border border-[#E0E0E0] bg-white px-2 py-1 text-xs text-[#242424]"
              aria-label="Filter by client"
            >
              <option value="ALL">All Clients</option>
              {clientIds.map((cid) => (
                <option key={cid} value={cid}>
                  {cid}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-[#E0E0E0] bg-[#FAF9F8] text-[11px] font-semibold uppercase tracking-wide text-[#616161]">
                <th className="px-4 py-2">Date</th>
                <th className="px-3 py-2">Client</th>
                <th className="px-3 py-2">Delivery Note</th>
                <th className="px-3 py-2">SKU</th>
                <th className="px-3 py-2 text-right">Shrink %</th>
                <th className="px-3 py-2 text-right">Calculated EUR</th>
                <th className="px-3 py-2">Decision</th>
                <th className="px-3 py-2">Rule Code</th>
                <th className="px-3 py-2">HITL</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#F0F0F0]">
              {filteredLines.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-4 py-8 text-center text-xs text-[#616161]">
                    No reconciled claim lines match the active filters.
                  </td>
                </tr>
              ) : (
                filteredLines.map((line) => (
                  <tr
                    key={line.line_id}
                    onClick={() => onInspectLine(line)}
                    className="cursor-pointer hover:bg-[#F5F9FE]"
                  >
                    <td className="whitespace-nowrap px-4 py-2 font-mono text-[11px] text-[#616161]">
                      {line.received_date}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-[#242424]">
                      {line.client_id}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] font-medium text-[#242424]">
                      {line.delivery_note_id}
                      {line.candidate_delivery_note_id && !line.confirmed_delivery_note_id && (
                        <span className="ml-1 text-amber-700">(? {line.candidate_delivery_note_id})</span>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-[#616161]">
                      {line.product_id}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 text-right font-mono tabular-nums text-[11px] text-[#616161]">
                      {line.shrinkage_pct}%
                    </td>
                    <td
                      className={`whitespace-nowrap px-3 py-2 text-right font-mono tabular-nums text-[11px] font-semibold ${
                        Number(line.calculated_eur) < 0 ? "text-rose-700" : "text-[#242424]"
                      }`}
                    >
                      {formatEurDisplay(line.calculated_eur)}
                    </td>
                    <td className="px-3 py-2">
                      <Badge tone={decisionTone(line.decision)}>{line.decision}</Badge>
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-[#424242]">{line.rule_code}</td>
                    <td className="px-3 py-2">
                      {line.hitl_status ? (
                        <Badge tone={hitlStatusTone(line.hitl_status)}>{line.hitl_status}</Badge>
                      ) : (
                        <span className="text-[#9CA3AF]">—</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function FileIcon({ ext }: { ext: string }) {
  if (ext === "xlsx") return <FileSpreadsheet className="h-3.5 w-3.5 text-emerald-700 shrink-0" />;
  if (ext === "eml") return <Mail className="h-3.5 w-3.5 text-[#0F6CBD] shrink-0" />;
  if (ext === "pdf") return <FileText className="h-3.5 w-3.5 text-rose-700 shrink-0" />;
  return <FileText className="h-3.5 w-3.5 text-slate-600 shrink-0" />;
}
