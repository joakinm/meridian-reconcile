import type {
  AuditLogEvent,
  ClaimFileRecord,
  ClaimLine,
  ClientRuleUpdate,
  GlobalRulesUpdate,
  HealthResponse,
  HitlResolvePayload,
  HitlResolveResponse,
  OverviewMetrics,
  ProcessBatchResponse,
  RiskPattern,
  RulesResponse,
  RulesUpdateResponse,
  UploadResultItem
} from "../types/api";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const errBody = (await response.json()) as {
        detail?: string | Array<{ loc?: Array<string | number>; msg?: string }>;
      };
      if (typeof errBody.detail === "string") {
        detail = errBody.detail;
      } else if (Array.isArray(errBody.detail) && errBody.detail.length > 0) {
        detail = errBody.detail
          .map((item) => {
            const loc = Array.isArray(item.loc) ? item.loc.slice(1).join(".") : "";
            return loc ? `${loc}: ${item.msg ?? "Invalid value"}` : item.msg ?? "Invalid value";
          })
          .join(" | ");
      }
    } catch {
      // Fallback to HTTP status message
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export const api = {
  getHealth(): Promise<HealthResponse> {
    return requestJson<HealthResponse>("/api/health");
  },

  getRules(): Promise<RulesResponse> {
    return requestJson<RulesResponse>("/api/rules");
  },

  updateGlobalRules(payload: GlobalRulesUpdate): Promise<RulesUpdateResponse> {
    return requestJson<RulesUpdateResponse>("/api/rules/global", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
  },

  updateClientRule(clientId: string, payload: ClientRuleUpdate): Promise<RulesUpdateResponse> {
    return requestJson<RulesUpdateResponse>(`/api/rules/clients/${encodeURIComponent(clientId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
  },

  listFiles(): Promise<{ files: ClaimFileRecord[] }> {
    return requestJson<{ files: ClaimFileRecord[] }>("/api/claims/files");
  },

  uploadFiles(files: File[]): Promise<{ uploaded: UploadResultItem[] }> {
    const formData = new FormData();
    for (const file of files) {
      formData.append("files", file);
    }
    return requestJson<{ uploaded: UploadResultItem[] }>("/api/claims/upload", {
      method: "POST",
      body: formData
    });
  },

  processFiles(options: { file_names?: string[]; force_re_evaluate?: boolean } = {}): Promise<ProcessBatchResponse> {
    return requestJson<ProcessBatchResponse>("/api/claims/process", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        file_names: options.file_names,
        force_re_evaluate: Boolean(options.force_re_evaluate)
      })
    });
  },

  listClaimLines(filters?: {
    decision?: string;
    client_id?: string;
    rule_code?: string;
    hitl_status?: string;
  }): Promise<{ lines: ClaimLine[] }> {
    const params = new URLSearchParams();
    if (filters?.decision) params.set("decision", filters.decision);
    if (filters?.client_id) params.set("client_id", filters.client_id);
    if (filters?.rule_code) params.set("rule_code", filters.rule_code);
    if (filters?.hitl_status) params.set("hitl_status", filters.hitl_status);
    const qs = params.toString();
    return requestJson<{ lines: ClaimLine[] }>(`/api/claims/lines${qs ? `?${qs}` : ""}`);
  },

  resolveHitl(lineId: string, payload: HitlResolvePayload): Promise<HitlResolveResponse> {
    return requestJson<HitlResolveResponse>(`/api/hitl/${encodeURIComponent(lineId)}/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
  },

  getOverview(): Promise<OverviewMetrics> {
    return requestJson<OverviewMetrics>("/api/analytics/overview");
  },

  getAuditLogs(filters?: {
    actor_type?: string;
    status?: string;
    correlation_id?: string;
    file_sha256?: string;
    limit?: number;
  }): Promise<{ total: number; events: AuditLogEvent[] }> {
    const params = new URLSearchParams();
    if (filters?.actor_type) params.set("actor_type", filters.actor_type);
    if (filters?.status) params.set("status", filters.status);
    if (filters?.correlation_id) params.set("correlation_id", filters.correlation_id);
    if (filters?.file_sha256) params.set("file_sha256", filters.file_sha256);
    if (filters?.limit) params.set("limit", String(filters.limit));
    const qs = params.toString();
    return requestJson<{ total: number; events: AuditLogEvent[] }>(
      `/api/analytics/audit-logs${qs ? `?${qs}` : ""}`
    );
  },

  getPatterns(): Promise<{ patterns: RiskPattern[] }> {
    return requestJson<{ patterns: RiskPattern[] }>("/api/analytics/patterns");
  }
};
