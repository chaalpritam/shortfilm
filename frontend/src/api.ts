// Typed client for the Shortfilm backend.

export type Stage =
  | "breakdown" | "storyboard" | "dialogue" | "blockout" | "lookdev"
  | "keyframes" | "qa" | "video" | "sound" | "lipsync" | "assembly";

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
  look: Partial<Look>;
  created_at: string;
}

export interface Look {
  style: string;
  palette: string[];
  palette_notes: string;
  contrast: string;
  film_stock: string;
  grain: string;
  lens: string;
  era: string;
  references: string;
  avoid: string;
}

export interface PackTarget {
  target: "look" | "character" | "location" | "keyframe";
  index?: number;
  entry_id?: string;
  view?: string;
  shot_id?: string;
  frame?: "first" | "last";
  corrections?: string[]; // what a review said the next attempt must show
}

export interface PromptPack {
  target: PackTarget;
  title: string;
  kind: string;
  slot: string;
  scene_id: string | null;
  shot_id: string | null;
  prompt: string;
  negative: string;
  midjourney: string;
  refs: { asset_id: string; role: "composition" | "character" | "location" | "style"; label: string; mime_type: string | null }[];
  hints: string[];
}

export interface TakeSuggestion {
  provider: string;
  name: string;
  reason: string;
  mode: string | null;
  estimate_usd: number | null; // one take
  wins: number;
  ready: boolean;
  problem: string | null;
}

export interface TakePack {
  shot_id: string;
  scene_id: string;
  title: string;
  shot_kind: string;
  prompt: string;
  full_prompt: string;
  negative: string;
  refs: { asset_id: string; role: "first_frame" | "last_frame" | "blockout" | "depth" | "character"; label: string; mime_type: string | null }[];
  shot_s: number;
  make_s: number;
  suggestions: TakeSuggestion[];
  hints: string[];
}

export interface ScriptElement {
  type: "action" | "dialogue" | "transition";
  text: string;
  character?: string;
  parenthetical?: string;
  extension?: string;
}

export interface Scene {
  id: string;
  project_id: string;
  index: number;
  heading: string;
  int_ext: string;
  location: string;
  time_of_day: string;
  synopsis: string;
  locked: boolean;
  budget_usd: number | null;
  scene_number: string | null;
  script_asset_id: string | null;
  characters: string[];
  elements: ScriptElement[];
}

export type ScreenDirection = "left" | "right" | "toward_camera" | "away_from_camera" | "none";

export interface Continuity {
  time_of_day: string;
  weather: string;
  wardrobe: { character: string; wardrobe: string }[];
  props_in_hand: { character: string; prop: string }[];
  physical_state: { character: string; state: string }[];
  notes: string;
}

export interface ShotSpec {
  description: string;
  size: string;
  angle: string;
  lens_mm: number;
  camera_move: string;
  camera_side: "A" | "B" | "neutral";
  subjects: string[];
  dialogue: { character: string; line: string }[];
  blocking: { character: string; action: string; position: string }[];
  eyelines: { character: string; looks: ScreenDirection }[];
  movement_direction: ScreenDirection;
  duration_s: number;
  mood: string;
  lighting: string;
  continuity: Continuity;
}

export const SHOT_SIZES = ["extreme_wide", "wide", "full", "medium_wide", "medium", "medium_close", "close", "extreme_close", "insert", "over_the_shoulder", "two_shot"];
export const ANGLES = ["eye_level", "high", "low", "overhead", "dutch", "pov"];
export const MOVES = ["static", "pan", "tilt", "push_in", "pull_out", "dolly", "truck", "crane", "handheld", "steadicam", "zoom"];
export const DIRECTIONS: ScreenDirection[] = ["none", "left", "right", "toward_camera", "away_from_camera"];

export interface ScriptView {
  asset: Asset;
  summary: {
    title: string;
    authors: string[];
    format: string;
    scene_count: number;
    characters: string[];
    scenes: { index: number; heading: string; characters: string[]; synopsis: string; dialogue_lines: number }[];
  };
}

export interface BibleEntry {
  id: string;
  kind: "character" | "location" | "prop";
  name: string;
  description: string;
  attributes: Record<string, unknown>;
}

export interface Issue {
  severity: "error" | "warning" | "info";
  rule: string;
  message: string;
  scene_id: string;
  shot_id: string | null;
}

export interface Shot {
  id: string;
  scene_id: string;
  index: number;
  spec: Partial<ShotSpec>;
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
  params: Record<string, unknown>;
  meta: Record<string, unknown>;
  notes: string | null;
}

export interface QACheck {
  name: string;
  score: number;
  verdict: "pass" | "warn" | "fail";
  source: "measured" | "critic";
  problem: string;
  fix: string;
}

export interface QAView {
  report: {
    id: string;
    asset_id: string;
    provider: string;
    model: string | null;
    verdict: "pass" | "warn" | "fail";
    score: number;
    summary: string;
    checks: QACheck[];
    decision: "accepted" | "rejected" | null;
  };
  verdict: "pass" | "warn" | "fail"; // after the user's decision
  outdated: boolean;
  corrections: string[];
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
  problem: string | null;
}

export interface BlenderStatus {
  found: boolean;
  path: string | null;
  version: string | null;
  problem: string | null;
}

export interface VoiceList {
  provider: string;
  problem: string | null;
  voices: { id: string; name: string; locale: string }[];
}

// ---------- the edit ----------

export interface EditClip {
  id: string;
  shot_id: string;
  trim_s: number;
  duration_s: number | null;
  transition: "cut" | "dissolve" | "fade";
  transition_s: number;
  hidden: boolean;
  take_audio: boolean;
  dialogue_db: number;
}

export interface EditSettings {
  aspect_ratio: string | null;
  match_colour: number;
  match_asset_id: string | null;
  lut_asset_id: string | null;
  lut_strength: number;
  grain: number;
  deflicker: boolean;
  smooth_motion: boolean;
  fade_in_s: number;
  fade_out_s: number;
  label_unfinished: boolean;
  dialogue: boolean;
  music: boolean;
  effects: boolean;
  dialogue_db: number;
  music_db: number;
  effects_db: number;
  duck_music: boolean;
  loudness_lufs: number;
}

export type ClipSource = "take" | "blockout" | "keyframe" | "storyboard" | "slate";

export interface ClipView {
  clip: EditClip;
  shot_id: string;
  scene_id: string;
  label: string;
  name: string;
  start_s: number;
  duration_s: number;
  overlap_s: number;
  source: { kind: ClipSource; asset_id: string | null; version: number | null; stale: boolean; approved: boolean; head_s: number; length_s: number | null };
  source_in_s: number;
  short_s: number;
  voice: { asset_id: string; final: boolean; stale: boolean } | null;
  cut_points: { at_s: number; why: string }[];
}

export interface SoundCue {
  id: string;
  asset_id: string;
  shot_id: string | null;
  at_s: number;
  duration_s: number | null;
  loop: boolean;
  gain_db: number;
  fade_s: number;
}

export interface CueView {
  cue: SoundCue;
  bus: "music" | "effects";
  name: string;
  start_s: number;
  duration_s: number;
  asset_id: string;
}

export interface EditView {
  clips: ClipView[];
  hidden: ClipView[];
  cues: CueView[];
  settings: EditSettings;
  custom_order: boolean;
  duration_s: number;
  fps: number;
  aspect_ratio: string;
  fingerprint: string;
  problems: string[];
}

export interface EditImport {
  changes: string[];
  unmatched: string[];
  applied: boolean;
}

export interface ReviewNote {
  id: string;
  asset_id: string | null;
  shot_id: string | null;
  at_s: number | null;
  author: string;
  text: string;
  resolved: boolean;
}

export interface LookPreset {
  name: string;
  look: Look;
  builtin: boolean;
}

export interface RunStep {
  id: string;
  title: string;
  ready: boolean;
  provider: string | null;
  why_not: string | null;
  estimate_usd: number;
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
  updateShot: (pid: string, shotId: string, b: Partial<Shot>) => patch<Shot>(`${P(pid)}/shots/${shotId}`, b),
  deleteShot: (pid: string, shotId: string) => del(`${P(pid)}/shots/${shotId}`),
  duplicateShot: (pid: string, shotId: string) => post<Shot>(`${P(pid)}/shots/${shotId}/duplicate`),
  reorderShots: (pid: string, sid: string, shot_ids: string[]) =>
    post<Shot[]>(`${P(pid)}/scenes/${sid}/shots/reorder`, { shot_ids }),
  lint: (pid: string) => get<Issue[]>(`${P(pid)}/lint`),

  script: (pid: string) => get<ScriptView | null>(`${P(pid)}/script`),
  uploadScript: (pid: string, form: FormData) => post<ScriptView>(`${P(pid)}/script`, form),
  importScript: (pid: string, replace: boolean) => post<Scene[]>(`${P(pid)}/script/import`, { replace }),

  bible: (pid: string) => get<BibleEntry[]>(`${P(pid)}/bible`),
  createBible: (pid: string, b: Partial<BibleEntry>) => post<BibleEntry>(`${P(pid)}/bible`, b),
  updateBible: (pid: string, id: string, b: Partial<BibleEntry>) => patch<BibleEntry>(`${P(pid)}/bible/${id}`, b),
  deleteBible: (pid: string, id: string) => del(`${P(pid)}/bible/${id}`),

  assets: (pid: string, q: Record<string, string> = {}) =>
    get<Asset[]>(`${P(pid)}/assets?${new URLSearchParams(q)}`),
  activateAsset: (pid: string, aid: string) => post<Asset>(`${P(pid)}/assets/${aid}/activate`),
  deleteAsset: (pid: string, aid: string) => del(`${P(pid)}/assets/${aid}`),
  uploadAsset: (pid: string, form: FormData) => post<Asset>(`${P(pid)}/assets/upload`, form),
  assetUrl: (pid: string, aid: string) => `${P(pid)}/assets/${aid}/file`,
  blenderStatus: () => request<BlenderStatus>("GET", "/api/settings/blender"),
  openInBlender: (pid: string, shotId: string) => post<Asset>(`${P(pid)}/shots/${shotId}/blockout/open`, {}),
  voices: (provider = "macos-say") => get<VoiceList>(`/api/settings/voices?provider=${provider}`),
  promptPack: (pid: string, target: PackTarget) => post<PromptPack>(`${P(pid)}/prompt-pack`, target),
  takePack: (pid: string, shotId: string, corrections: string[] = []) =>
    post<TakePack>(`${P(pid)}/shots/${shotId}/take-pack`, { corrections }),
  approveTake: (pid: string, aid: string, approved: boolean) => post<Asset>(`${P(pid)}/takes/${aid}/approve`, { approved }),

  takeSoundUrl: (pid: string, aid: string) => `${P(pid)}/takes/${aid}/sound`,
  mergeNext: (pid: string, shotId: string) => post<Shot>(`${P(pid)}/shots/${shotId}/merge-next`),
  runPlan: (pid: string, sceneId?: string) => get<RunStep[]>(`${P(pid)}/run-plan${sceneId ? `?scene_id=${sceneId}` : ""}`),

  lookPresets: () => get<LookPreset[]>("/api/look-presets"),
  saveLookPreset: (pid: string, name: string) => post<LookPreset>(`${P(pid)}/look-presets`, { name }),
  applyLookPreset: (pid: string, name: string) => post<Project>(`${P(pid)}/look-presets/apply`, { name }),
  deleteLookPreset: (name: string) => del(`/api/look-presets/${encodeURIComponent(name)}`),

  edit: (pid: string) => get<EditView>(`${P(pid)}/edit`),
  saveClips: (pid: string, clips: EditClip[]) => put<EditView>(`${P(pid)}/edit/clips`, { clips }),
  saveEditSettings: (pid: string, b: Partial<EditSettings>) => patch<EditView>(`${P(pid)}/edit/settings`, b),
  resetEdit: (pid: string) => post<EditView>(`${P(pid)}/edit/reset`),
  exportUrl: (pid: string, format: string) => `${P(pid)}/edit/export/${format}`,
  importEdit: (pid: string, form: FormData, apply: boolean) => post<EditImport>(`${P(pid)}/edit/import?apply=${apply}`, form),
  addCue: (pid: string, b: Partial<SoundCue>) => post<SoundCue>(`${P(pid)}/edit/cues`, b),
  updateCue: (pid: string, id: string, b: Partial<SoundCue>) => put<SoundCue>(`${P(pid)}/edit/cues/${id}`, b),
  deleteCue: (pid: string, id: string) => del(`${P(pid)}/edit/cues/${id}`),

  notes: (pid: string) => get<ReviewNote[]>(`${P(pid)}/notes`),
  addNote: (pid: string, b: Partial<ReviewNote>) => post<ReviewNote>(`${P(pid)}/notes`, b),
  updateNote: (pid: string, id: string, b: Partial<ReviewNote>) => patch<ReviewNote>(`${P(pid)}/notes/${id}`, b),
  deleteNote: (pid: string, id: string) => del(`${P(pid)}/notes/${id}`),
  importNotes: (pid: string, form: FormData) => post<ReviewNote[]>(`${P(pid)}/notes/import`, form),
  reviewPackageUrl: (pid: string, aid: string, withNotes: boolean) => `${P(pid)}/notes/package/${aid}?with_notes=${withNotes}`,

  reviews: (pid: string) => get<QAView[]>(`${P(pid)}/qa`),
  decideReview: (pid: string, id: string, decision: "accepted" | "rejected" | null) => patch<QAView>(`${P(pid)}/qa/${id}`, { decision }),

  jobs: (pid: string) => get<Job[]>(`${P(pid)}/jobs`),
  submitJob: (pid: string, b: JobRequest) => post<Job>(`${P(pid)}/jobs`, b),
  estimateJob: (pid: string, b: JobRequest) =>
    post<{ estimate_usd: number; over_budget: { message: string } | null }>(`${P(pid)}/jobs/estimate`, b),
  cancelJob: (pid: string, jid: string) => post<Job>(`${P(pid)}/jobs/${jid}/cancel`),
  retryJob: (pid: string, jid: string) => post<Job>(`${P(pid)}/jobs/${jid}/retry`),
  costs: (pid: string) => get<CostSummary>(`${P(pid)}/costs`),
  eventsUrl: (pid: string) => `${P(pid)}/events`,

  settings: () => get<SettingsView>("/api/settings"),
  setStageDefaults: (b: Record<string, string>) => put<Record<string, string>>("/api/settings/stage-defaults", b),
  setSecret: (name: string, value: string) => put<void>(`/api/settings/secrets/${name}`, { value }),
  deleteSecret: (name: string) => del(`/api/settings/secrets/${name}`),
};

export interface JobRequest {
  kind: string;
  params?: Record<string, unknown>;
  shot_id?: string;
  scene_id?: string;
  allow_over_budget?: boolean;
}

export const money = (n: number | null | undefined) =>
  n == null ? "—" : `$${n.toFixed(2)}`;

export const label = (s: string) => s.replace(/_/g, " ");
