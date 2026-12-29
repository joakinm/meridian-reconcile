import type { ReactNode } from "react";

type BadgeTone = "emerald" | "amber" | "rose" | "blue" | "slate";

const TONE_CLASSES: Record<BadgeTone, string> = {
  emerald: "bg-emerald-50 text-emerald-800 border-emerald-200",
  amber: "bg-amber-50 text-amber-800 border-amber-200",
  rose: "bg-rose-50 text-rose-800 border-rose-200",
  blue: "bg-[#EBF3FC] text-[#0F6CBD] border-[#CFE4FA]",
  slate: "bg-slate-100 text-slate-700 border-slate-200"
};

export function Badge({ tone, children }: { tone: BadgeTone; children: ReactNode }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-sm border px-2 py-0.5 text-[11px] font-semibold tracking-wide whitespace-nowrap ${TONE_CLASSES[tone]}`}
    >
      {children}
    </span>
  );
}

export function decisionTone(decision: string): BadgeTone {
  if (decision === "AUTO_APPROVED") return "emerald";
  if (decision === "HUMAN_REVIEW") return "amber";
  if (decision === "AUTO_REJECTED") return "slate";
  return "blue";
}

export function auditStatusTone(status: string): BadgeTone {
  if (status === "SUCCESS") return "emerald";
  if (status === "ESCALATED") return "amber";
  if (status === "BLOCKED" || status === "ERROR") return "rose";
  return "slate";
}

export function hitlStatusTone(status: string | null): BadgeTone {
  if (status === "APPROVED") return "emerald";
  if (status === "REJECTED") return "rose";
  if (status === "ON_HOLD") return "blue";
  if (status === "PENDING") return "amber";
  return "slate";
}

export function severityTone(severity: string): BadgeTone {
  if (severity === "HIGH") return "rose";
  if (severity === "MEDIUM") return "amber";
  return "blue";
}
