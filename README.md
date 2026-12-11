# Shortfilm

Turn a locked short-film script into a finished short: script breakdown → storyboards and
scratch dialogue → Blender blockout → AI keyframes → AI video per shot → assembled film. You
review, pick and redo things at every stage.

The full phased plan is in [PLAN.md](PLAN.md). **Status: Phase 0 (foundation) is done.**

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
  Claude) are listed in Settings; their adapters come in later phases.
- **Provider choice per stage**: global default → project override → shot override.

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
