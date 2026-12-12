# Shortfilm

Turn a locked short-film script into a finished short: script breakdown → storyboards and
scratch dialogue → Blender blockout → AI keyframes → AI video per shot → assembled film. You
review, pick and redo things at every stage.

The full phased plan is in [PLAN.md](PLAN.md). **Status: Phases 0 (foundation) and 1 (script & breakdown) are done.**

## Requirements

- macOS with [uv](https://docs.astral.sh/uv/), Node 20+ and [pnpm](https://pnpm.io)
- FFmpeg (`brew install ffmpeg`): used by the mock providers now, and by assembly later
- Blender (`brew install --cask blender`): needed from Phase 2

## Run it

```sh
make setup   # install backend and frontend dependencies
make dev     # backend on :8000, UI on http://localhost:5173
make test    # backend tests
make lint    # ruff + TypeScript type check
```

Everything the app makes goes under `data/` (git-ignored): the SQLite database, API keys in
`data/secrets.json` (readable only by you), and one folder per project:

```
data/projects/<id>/
  script/  bible/{characters,locations,look}/  edit/
  scenes/<NN>_<scene>/shots/<NN>_<shot>/<kind>/<slot>_v001.png
```

Set `SHORTFILM_DATA_DIR` to keep data somewhere else.

## What Phase 0 gives you

- **Projects, scenes, shots**: aspect ratio, fps, draft/final quality mode, scene locking.
- **Versioned assets**: every generation is kept; one version per shot/kind/slot is active.
  Each asset records provider, model, prompt, seed, params, inputs and cost.
- **Stale tracking**: switch to a new character reference, or edit a shot's spec, and everything
  made from the old one is flagged stale.
- **Job queue**: runs in the background with live progress (SSE), cancel and retry. Jobs cut off
  by a restart are marked failed rather than re-run, so a provider is never paid twice.
- **Costs and budgets**: every job is priced before it runs. Project and scene budgets block
  over-budget jobs unless you choose "Run anyway".
- **Providers**: image and video adapter interfaces; offline FFmpeg **mock** providers so the
  pipeline runs with no keys; a **manual upload** provider (e.g. for Midjourney). The planned
  providers (Nano Banana, Seedance, Kling, Veo, Runway, Luma, Wan VACE, FLUX, ElevenLabs,
  ...) are listed in Settings; their adapters come in later phases.
- **Provider choice per stage**: global default → project override → shot override.

## What Phase 1 adds

- **Script ingest**: upload Fountain, Final Draft (.fdx) or a text PDF. The app shows a summary
  (scenes, characters), then imports scenes on request. Re-import replaces scenes only if none
  are locked or have generated assets.
- **Breakdown into shots**, with a choice of provider and a cost estimate before it runs:
  - *Rule-based (offline)*: free; an establishing wide, a shot per action beat, and singles or
    over-the-shoulders for dialogue, with consistent eyelines.
  - *Claude* (`claude-opus-5-5`, needs an Anthropic key in Settings): a full shot list as
    structured output. Server-side refusal fallbacks are on, so a declined request is retried on
    another model automatically.
- **Continuity tracker**: wardrobe, props in hand, physical state, time of day and weather per
  shot, carried from scene to scene and editable.
- **Film-grammar checks**: crossing the line, mismatched eyelines, flipped screen direction,
  jump cuts, missing coverage, dialogue that can't fit the shot, wardrobe changes inside a scene
  or across a CONTINUOUS cut. Click an issue to open its shot.
- **Shot list editing**: framing, lens, camera move and side of the line, eyelines, continuity;
  add, duplicate, reorder, delete; lock a scene to freeze it.
- **Bible**: characters, locations and props, seeded from the script and filled in by the
  breakdown. Edits you make are kept on re-import.

## Layout

```
backend/   FastAPI app (shortfilm/), tests/
  shortfilm/api/        HTTP routes
  shortfilm/jobs/       queue, events, built-in jobs
  shortfilm/providers/  adapter interfaces, mock adapters, catalog, generation jobs
  shortfilm/assets.py   versioning, lineage, stale propagation
  shortfilm/costs.py    spend, reservations, budget checks
frontend/  React + Vite UI
```
