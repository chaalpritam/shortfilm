# Shortfilm — Build Plan

Turn a locked ("bound") short-film script into a finished short film:

```
Script ─► Breakdown ─► Storyboard + ─► Blockout ─► Keyframes ─► QA ─► Shot videos ─► QA ─► Final cut
          (scenes,     scratch audio   (Blender)   (Nano Banana,      (Seedance,           (FFmpeg,
           shots,      + animatic                   Midjourney…)       Kling, Veo, Wan…)    grade, audio)
           bible)
   ▲           ▲              ▲             ▲            ▲                  ▲                  ▲
   └──────────── user reviews at every gate: edit · pick variant · regenerate · override ───────┘
```

**Guiding principle:** every stage produces reviewable, versioned artifacts. Nothing is
overwritten; each shot keeps all its versions with one marked *active*. Changing anything
marks everything downstream as *stale* so only what is affected gets regenerated.

The three highest-leverage quality features are **identity kits**, **dialogue-driven timing**
and the **auto-QA critic**. If time is short, prioritise those.

---

## Architecture

| Layer | Choice | Why |
|---|---|---|
| Backend | Python 3.12+, FastAPI, SQLModel | Blender's `bpy` is Python; one language end-to-end |
| DB | SQLite (Postgres later if hosted) | Local-first, zero setup |
| Jobs | Built-in persistent async job queue (DB-backed) | Long renders/generations; no Redis needed locally |
| Live progress | Server-Sent Events | Simple, one-way, works with plain fetch |
| Storage | `data/projects/<id>/…` folder tree | Human-browsable; open in Blender/Resolve directly |
| Frontend | React + Vite + TypeScript | One screen per stage |
| Blender | `blender -b file.blend -P build_shot.py -- shot.json` | Headless, scriptable, reproducible |
| Providers | `ImageProvider` / `VideoProvider` / `TTSProvider` / `LLMProvider` adapters + registry | Swap models per project or per shot |

**Data model:** `Project → Scene → Shot → Asset (versioned) ; Job ; CostEntry`

- `Asset` covers everything produced: script, shot list, storyboard, dialogue audio,
  blockout video, control passes, reference sheets, keyframes, video takes, final cut.
- Each asset records **prompt, seed, provider, model, params, inputs, cost** (reproducibility).
- `AssetInput` edges form the lineage graph → stale propagation.

---

## Phase 0 — Foundation
- Repo, project folder layout, DB schema (Project / Scene / Shot / Asset / Job / CostEntry).
- Job queue with live progress (SSE), cancel, crash recovery.
- Settings: API keys (stored locally, never echoed back), default provider per stage.
- **Cost tracking:** estimate before run, actual after; per-project **budget** with enforcement;
  **draft vs. final** quality mode.
- **Versioning & dependency tracking:** asset versions, active selection, lineage, stale flags.
- Provider adapter interfaces + registry, with `mock` (offline placeholder output) and
  `manual` (user uploads, e.g. Midjourney without an API) adapters.
- Minimal UI: projects, project dashboard (stages, jobs, budget), settings.

**Done when:** create a project, run a demo job, watch live progress, see the produced asset,
its cost against budget, and stale propagation when an input changes.

## Phase 1 — Script ingest, breakdown & bible
- Parse **Fountain**, **Final Draft .fdx**, **PDF** → scenes (INT/EXT, location, time, characters,
  action, dialogue).
- LLM breakdown → structured **shot list** per scene: shot size, lens, camera move, blocking
  beats, duration, dialogue, mood/lighting.
- **Continuity tracker:** per-shot wardrobe state, props in hand, injuries/dirt, time of day,
  weather — auto-extracted, editable, injected into every downstream prompt.
- **Film-grammar linter:** 180° rule, eyelines, screen direction, coverage sufficiency.
- **Bible:** characters, locations, look/style references (filled out in Phase 3).
- User: edit/split/merge/reorder shots, change camera/lens, lock scenes.

**Status: done** (branch `phase-1`). Split is "duplicate, then edit both"; a one-click
merge is not built yet. The Claude breakdown is tested against a stubbed client only.

## Phase 1.5 — Storyboards, scratch audio & timed animatic
- **Scratch dialogue via TTS** right after breakdown → **shot durations from real line lengths**.
- Cheap sketch **storyboard frames** per shot → approve framing/coverage before 3D or expensive gen.
- Timed **animatic** (boards + scratch dialogue + temp music) to judge pacing early.

**Status: done** (branch `phase-1-5`, on top of `phase-2`). Scratch voices are the Mac's own
(`say`), cast automatically per character or picked in the Bible; a parenthetical like
"(whispering)" or "(shouting)" changes the pace. Reading a shot's lines retimes it to the
reading plus a beat (locked scenes are left alone). Boards are pencil sketches drawn from the
blockout staging (one Blender frame), or come from any image provider. One animatic job uses
the best picture each shot has (blockout, then board, then a slate) with its dialogue, and
lays uploaded temp music under it.

## Phase 2 — 3D blockout in Blender
- `build_shot.py` reads shot JSON → set from **proxy assets** (location templates, low-poly props),
  **mannequins** with a **pose library** driven by script verbs (sit, walk, reach, look-at),
  movement along blocking paths.
- **Lighting blockout:** key direction, sun position, practicals matched to time of day.
- **Camera rig** with real focal length / sensor; moves (dolly, pan, push-in); data flows into prompts.
- Render per shot (EEVEE/Workbench) + **control passes**: depth, normals, pose skeleton,
  edges (canny), **per-character ID masks**.
- Blockout animatic (the same animatic, with blockout clips in place of boards; keeps timing).
- User: regenerate a shot, tweak camera in UI, or **Open in Blender** → edit → re-render
  (manual edits are picked up).

**Status: done** (branch `phase-2`, built ahead of Phase 1.5). Mannequins are jointed
primitives, not rigged characters; the pose library is stand, sit, walk, reach, point, lean,
crouch and lie. Lighting is keyed from time of day plus a few cues in the lighting notes (neon,
headlights, candle, flashlight, backlight).

## Phase 3 — Look development & keyframes
- **Look bible:** style frames, palette, contrast, film stock, grain, lens character.
- **Identity kits:** character turnaround (front/¾/side/back), face close-up, expressions,
  wardrobe per scene; optional per-character LoRA where a provider supports it.
- **Location kits:** establishing + reverse angles per set for matched shot/reverse coverage.
- Keyframes per shot (2–4 variants, first and optional last frame) from: shot JSON + bible +
  continuity + **blockout frame / depth as composition control** + identity references.
- Providers: **Nano Banana** (Gemini image, official API, multi-reference — default),
  **Midjourney** (verify API availability; fallback `manual` upload adapter), Flux + ControlNet,
  GPT-image, Ideogram.
- User: provider per shot, variant count, pick hero, inpaint/edit, regenerate.

**Status: done, except real image APIs** (branch `phase-3`, on `phase-1-5`). The user has
no Gemini key, so Midjourney by hand is the main route: each look frame, sheet, location
view and keyframe has a ready prompt (with `--ar`, `--style raw` and `--no`) and its
reference images, labelled with how to attach them; the result is uploaded back with its
lineage. Keyframes use the blockout frame for composition, the sheets of the people in
frame, the location's establishing view and a look frame for style, and go out of date when
any of them changes. Nano Banana and FLUX adapters are still to build: they need a key to
test against. Inpaint/edit is not built.

## Phase 3.5 — Auto-QA critic (reused in Phase 4)
- Vision model scores each frame/clip: identity match vs. kit, continuity correctness,
  **composition match vs. blockout** (depth/silhouette IoU), artifacts (hands, faces,
  flicker, morphing, garbled text).
- Auto-retry failures within a per-shot budget; surface the top takes with reasons.

**Status: done, with Claude untested live** (on `main`). Two critics: free measured checks, and
Claude vision (tested against a stubbed client only, like the breakdown; scores need
calibrating on real pictures). Composition is box overlap (IoU) between the people Claude
locates and the blockout's character masks; without Claude it is an edge match along the
masks' outlines, which only ever warns. Depth comparison is not built. The retry budget is per
frame. Refining needs a connected image model, so for Midjourney by hand a failed review
produces a corrected prompt instead. Takes are judged from five sampled frames: length and
stillness are measured, flicker and morphing are left to Claude.

## Phase 4 — Video generation per shot
**Done.** Seedance, Kling, Veo and Wan VACE through fal.ai, or by hand. Runway and Luma are not built.
Handles are at the end only: first-frame models start on the keyframe.

| Mode | Inputs | Best for |
|---|---|---|
| Image → video | keyframe + motion prompt | most shots |
| First + last frame | 2 keyframes | controlled moves, transitions |
| Video → video / control | blockout + depth/pose + keyframe | exact blocking & camera |

- Models: **Seedance**, Kling, Veo, Runway, Luma, **Wan VACE** (open, depth/pose control).
  Verify each API's current capabilities before writing its adapter.
- **Smart routing:** classify shot (dialogue CU, action wide, landscape, VFX) → suggest model;
  learn from approvals ("which model won" log). User can always override.
- **Handles:** generate ~1 s extra head/tail for trim room.
- Auto-split long shots and chain (last frame → next first frame).
- **Content-filter fallback:** rephrase or route to another model on refusal.
- User: model per shot, multiple takes, side-by-side compare vs. blockout, approve.

## Phase 5 — Assembly, finishing & export
**Done**, except AI upscaling: 4K is a plain enlargement.

- Timeline from approved takes using blockout timing; **cut on action** points from blockout.
- Missing shots fall back to blockout clip → the film always plays end to end.
- **Finishing:** color-match every shot to a reference frame, film LUT, unified grain,
  upscale (4K), frame interpolation to 24 fps, deflicker.
- **Audio:** loudness normalisation (−14 LUFS web), music ducking under dialogue.
- Export MP4 + **OpenTimelineIO / FCPXML / EDL** for Resolve / Premiere.
- User: transitions per cut, trim handles, resolution/aspect, audio on/off.

## Phase 6 — Audio, lip-sync & collaboration
**Done.** Sharing is a review package (zip) rather than a hosted page, to stay local-first.

- Final dialogue (per-character voices), **lip-sync / close-up pass** for dialogue shots.
- Music & SFX generation/library, mix.
- **NLE round-trip:** re-import edited OTIO timeline from Resolve/Premiere.
- Batch "run whole scene", presets/templates, sharing & review notes.

---

## Cross-cutting (built in Phase 0, used everywhere)
- **Versioning & reproducibility:** prompt, seed, model version, references, cost per asset;
  "recreate with one tweak"; version compare.
- **Dependency tracking:** change a character's wardrobe → every downstream shot flagged stale.
- **Cost controls:** per-project & per-scene budgets; estimates before every run; draft mode
  (low-res/cheap model) vs. final mode.
- **Review UX:** side-by-side blockout / keyframe / take with synced playback; frame notes.

## Build order
1. **Phase 0** foundation.
2. **Thin vertical slice:** one hardcoded scene through every stage with one provider each
   (Fountain → LLM shots → Blender → Nano Banana → one video model → FFmpeg).
3. Widen each phase in order.

**Risks to test early:** cross-shot character consistency; how faithfully video models follow
blockout motion (only some accept depth/pose control); Midjourney API access; cost per
finished minute.

---

## Decisions log
| Question | Current default | Status |
|---|---|---|
| Script format | Fountain first, then FDX, then PDF | assumed — confirm |
| Local vs hosted | **Local-first Mac app** (Blender runs locally) | assumed — confirm |
| Providers / keys | Adapters for all; `mock` + `manual` work with no keys | no keys; paid adapters untested live |
| Audio in v1 | Scratch TTS for timing (Phase 1.5); final audio Phase 6 | done |
| Breakdown LLM | Claude Opus 5.5 with server-side refusal fallbacks; offline rules provider is the free default | done (Phase 1) |
| Blender | Blender 5.1 installed; renders run headless with EEVEE (Workbench for masks) | done |
| Phase order | Phase 2 built before 1.5 once Blender was installed | done |
| Mac app | Tauri shell with the backend and Python bundled; Apple Silicon, unsigned | step 1 done; next: first-launch setup (FFmpeg, Blender, keys in the Keychain), then a .dmg |
