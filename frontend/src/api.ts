// Typed client for the Shortfilm backend.

export type Stage =
  | "breakdown" | "storyboard" | "dialogue" | "blockout" | "lookdev"
  | "keyframes" | "qa" | "video" | "assembly";

export type QualityMode = "draft" | "final";
export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface Project {
  id: string;
  name: string;
  description: string;
  fps: number;
  aspect_ratio: string;
  quality_mode: QualityMode;
  budget_usd: number | null;
  provider_overrides: Record<string, string>;
  created_at: string;
}

export interface Scene {
  id: string;
  project_id: string;
  index: number;
  heading: string;
  synopsis: string;
  locked: boolean;
  budget_usd: number | null;
}

export interface Shot {
  id: string;
  scene_id: string;
  index: number;
  spec: Record<string, unknown>;
  duration_s: number;
  provider_overrides: Record<string, string>;
}

export interface Asset {
  id: string;
  project_id: string;
  scene_id: string | null;
  shot_id: string | null;
  kind: string;
  slot: string;
  version: number;
  is_active: boolean;
  stale: boolean;
  path: string | null;
  mime_type: string | null;
  provider: string | null;
  model: string | null;
  prompt: string | null;
  seed: number | null;
  cost_usd: number;
  created_at: string;
}

export interface Job {
  id: string;
  project_id: string;
  shot_id: string | null;
  kind: string;
  status: JobStatus;
  progress: number;
  message: string;
  params: Record<string, unknown>;
  error: string | null;
  estimated_cost_usd: number;
  actual_cost_usd: number;
  created_at: string;
}

export interface CostSummary {
  budget_usd: number | null;
  spent_usd: number;
  reserved_usd: number;
  remaining_usd: number | null;
  by_provider: Record<string, number>;
}

export interface ProviderInfo {
  id: string;
  name: string;
  type: string;
  stages: Stage[];
  modes: string[];
  secrets: string[];
  implemented: boolean;
  upload_only: boolean;
  notes: string;
}

export interface SecretStatus {
  name: string;
  configured: boolean;
  source: "app" | "env" | null;
  used_by: string[];
}

export interface SettingsView {
  stages: Stage[];
  stage_defaults: Record<string, string>;
  providers: ProviderInfo[];
  secrets: SecretStatus[];
}

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown) {
    super(typeof detail === "string" ? detail : (detail as { message?: string })?.message ?? `HTTP ${status}`);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method, headers: {} };
  if (body instanceof FormData) {
    init.body = body;
  } else if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { "Content-Type": "application/json" };
  }
  const res = await fetch(path, init);
  if (!res.ok) {
    let detail: unknown = res.statusText;
    try {
      detail = (await res.json()).detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, detail);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

const get = <T>(p: string) => request<T>("GET", p);
const post = <T>(p: string, b?: unknown) => request<T>("POST", p, b ?? {});
const patch = <T>(p: string, b: unknown) => request<T>("PATCH", p, b);
const put = <T>(p: string, b: unknown) => request<T>("PUT", p, b);
const del = (p: string) => request<void>("DELETE", p);

const P = (id: string) => `/api/projects/${id}`;

export const api = {
  projects: () => get<Project[]>("/api/projects"),
  project: (id: string) => get<Project>(P(id)),
  createProject: (b: Partial<Project>) => post<Project>("/api/projects", b),
  updateProject: (id: string, b: Partial<Project>) => patch<Project>(P(id), b),
  deleteProject: (id: string) => del(P(id)),

  scenes: (pid: string) => get<Scene[]>(`${P(pid)}/scenes`),
  createScene: (pid: string, b: Partial<Scene>) => post<Scene>(`${P(pid)}/scenes`, b),
  updateScene: (pid: string, sid: string, b: Partial<Scene>) =>
    patch<Scene>(`${P(pid)}/scenes/${sid}`, b),
  shots: (pid: string, sid: string) => get<Shot[]>(`${P(pid)}/scenes/${sid}/shots`),
  createShot: (pid: string, sid: string, b: Partial<Shot>) =>
    post<Shot>(`${P(pid)}/scenes/${sid}/shots`, b),

  assets: (pid: string, q: Record<string, string> = {}) =>
    get<Asset[]>(`${P(pid)}/assets?${new URLSearchParams(q)}`),
  activateAsset: (pid: string, aid: string) => post<Asset>(`${P(pid)}/assets/${aid}/activate`),
  deleteAsset: (pid: string, aid: string) => del(`${P(pid)}/assets/${aid}`),
  uploadAsset: (pid: string, form: FormData) => post<Asset>(`${P(pid)}/assets/upload`, form),
  assetUrl: (pid: string, aid: string) => `${P(pid)}/assets/${aid}/file`,

  jobs: (pid: string) => get<Job[]>(`${P(pid)}/jobs`),
  submitJob: (pid: string, b: { kind: string; params?: Record<string, unknown>; shot_id?: string; allow_over_budget?: boolean }) =>
    post<Job>(`${P(pid)}/jobs`, b),
  cancelJob: (pid: string, jid: string) => post<Job>(`${P(pid)}/jobs/${jid}/cancel`),
  retryJob: (pid: string, jid: string) => post<Job>(`${P(pid)}/jobs/${jid}/retry`),
  costs: (pid: string) => get<CostSummary>(`${P(pid)}/costs`),
  eventsUrl: (pid: string) => `${P(pid)}/events`,

  settings: () => get<SettingsView>("/api/settings"),
  setStageDefaults: (b: Record<string, string>) => put<Record<string, string>>("/api/settings/stage-defaults", b),
  setSecret: (name: string, value: string) => put<void>(`/api/settings/secrets/${name}`, { value }),
  deleteSecret: (name: string) => del(`/api/settings/secrets/${name}`),
};

export const money = (n: number | null | undefined) =>
  n == null ? "—" : `$${n.toFixed(2)}`;
