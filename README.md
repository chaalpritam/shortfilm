# Shortfilm

Turn a locked short-film script into a finished short: script breakdown → storyboards and
scratch dialogue → Blender blockout → AI keyframes → AI video per shot → assembled film. You
review, pick and redo things at every stage.

The full phased plan is in [PLAN.md](PLAN.md). **Status: all phases are built.** Everything works with no API keys, by hand or offline; adding a key in Settings switches on the matching paid models. The paid adapters were written from each service's public docs and tested against stand-ins, not yet with real keys.

## Requirements

- macOS with [uv](https://docs.astral.sh/uv/), Node 20+ and [pnpm](https://pnpm.io)
- FFmpeg (`brew install ffmpeg`): used for every clip, cut and sound
- Blender 4.2 or newer (`brew install --cask blender`), for the blockout. Found automatically
  on PATH or in /Applications; set `SHORTFILM_BLENDER_PATH` to use another copy.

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

## The Mac app

```sh
make app        # builds desktop/build/Shortfilm.app; drag it to Applications
make app-dev    # opens the app window on this repo's backend, for working on the app itself
make app-clean  # frees the few GB of compiled Rust
```

Building needs [Rust](https://rustup.rs) as well as the tools above. The built app has the UI,
the backend and its own Python inside, so running it needs none of them. FFmpeg and Blender are
still found on the Mac for now. It is for Apple Silicon and isn't signed with an Apple
certificate, so other Macs will warn about it.

- Projects and keys live in `~/Library/Application Support/Shortfilm`, separate from the repo's
  `data/`. The log is in `~/Library/Logs/Shortfilm`. Both open from the menus.
- Closing the window leaves jobs running; click the Dock icon to bring it back. Quitting from
  the menu or with Cmd+Q asks first if a job is running.
- Downloads are saved to the Downloads folder and shown in Finder.

`desktop/src-tauri` is a small [Tauri](https://tauri.app) shell. It starts
`shortfilm.desktop`, which serves the UI and API on 127.0.0.1 only and refuses requests from
other websites, and stops it on quit.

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
  pipeline runs with no keys; a **manual upload** provider (e.g. for Midjourney). Runway,
  Luma and a Midjourney API are listed in Settings but have no adapter.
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

## With and without keys

| Step | No key | With a key |
|---|---|---|
| Breakdown | Rule-based | Claude (`ANTHROPIC_API_KEY`) |
| Boards, scratch lines, blockout | Free on this Mac | – |
| Look and keyframes | Copy the prompt into Midjourney, upload the result | Nano Banana, FLUX (`FAL_KEY`) |
| Quality check | Measured checks | Claude |
| Video takes | Copy the prompt and frames into any app, upload the take | Seedance, Kling, Veo, Wan VACE (`FAL_KEY`) |
| Final dialogue | Upload recordings | ElevenLabs (`ELEVENLABS_API_KEY`) |
| Lip-sync | Download the take and its sound, upload the synced take | Sync Lipsync 2 (`FAL_KEY`) |
| Music and effects | Offline backgrounds, or upload files | ElevenLabs |
| Edit, finish, render, export | Free on this Mac | – |

## What Phase 6 adds

- **Run everything**: one button takes a scene or the film through every step that can run,
  filling in only what is missing. Steps with no model are skipped and say why; the whole run
  is priced against your budget first. Nothing is approved for you.
- **Final dialogue** beside the scratch reading: recorded by ElevenLabs (a voice per character
  in the Bible) or uploaded. It never changes shot lengths.
- **Lip-sync** for a take, as a new version with the same trim room.
- **Music and effects**: a library, placed from the film's start or a shot's, with level, fades
  and looping. Offline backgrounds: rain, wind, sea, city, machine hum, room tone, night drone.
- **Looks to start from**: five built in, plus your own, usable in every film.
- **Review notes** on a cut. **Send it to someone**: a zip with the video and a page that opens
  in any browser; they send back a small notes file. Nothing is uploaded anywhere.
- **Merge with next** joins two shots. Boards, blockouts and scratch lines of the second are
  dropped (they are free to remake); it refuses if that shot has pictures or takes you made.

## What Phase 5 adds

- **The film** always plays from start to end: each shot shows its chosen take, else its
  blockout, keyframe, board or a slate. The edit follows the shot list until you reorder it.
- **Edit**: drag to reorder, start later, change lengths, leave shots out, dissolve or fade
  through black, and cut-on-action points read from the blockout.
- **Finish**: colour matching between shots, a .cube LUT, film grain, deflicker, smoothing for
  low-frame-rate takes, fades, any aspect ratio. Draft, final or 4K (4K is a plain enlargement,
  not AI upscaling).
- **Sound mix**: dialogue, music and effects levels, music lowered under speech, and loudness
  set to −14 LUFS (or a broadcast level).
- **Other editing apps**: export OpenTimelineIO, Final Cut XML, EDL and SRT subtitles. An
  edited .otio can be brought back; you see what would change before it is used. Dissolves
  appear as markers in Final Cut XML.

## What Phase 4 adds

- **Video takes** per shot: first frame, first and last frame, or following the blockout's depth.
  Takes get extra time at the end to trim; long shots are made in pieces and joined.
- **Suggested model** for each kind of shot, which learns from the takes you approve.
- If a model refuses a prompt, a plainer one is tried, then the next model.
- **By hand**: copy the motion prompt, download the frames, upload the take.
- **Compare** a take with the blockout or another take, playing in step. Approve one.
- **Change one thing** about a picture and keep the rest (needs Nano Banana).

## What Phase 3.5 adds

- **Quality check** for keyframes (and video takes, from sampled frames), with a score, what is
  wrong and what to show instead for each check. Choose who checks:
  - *Measured checks (offline, the default)*: free. Size, shape, exposure, blank frames, clip
    length, and whether the outlines line up with the blockout's character masks. The outline
    check is a hint and never fails a picture; faces and continuity are not judged.
  - *Claude* (`claude-opus-5-5`, needs an Anthropic key): compares the picture with the
    character sheets, set, look frame and brief for the same person, continuity, story,
    artifacts and look. It also locates each person, so composition is computed as overlap
    with the blockout. Roughly 5 to 10 cents a picture, priced before it runs. The picture and
    its references are sent to Anthropic.
- **Your call wins**: accept a picture that failed or reject one that passed. Reviews go out of
  date when the shot or anything they were compared with changes.
- **Fixing by hand**: a picture that didn't pass gives a *corrected* Midjourney prompt.
- **Refine until it passes** (connected image models): make, check and remake with the fixes,
  2 rounds and $1 per frame at most. It starts from the versions you have, and never swaps
  your pick for another picture that also failed.
- **Quality check card**: how many picks pass across the film, with a link to each problem.

## What Phase 3 adds

- **Look bible**: style, palette, contrast, film stock, grain, lens character, era,
  references and things to avoid. It is written into every image prompt.
- **Kits** that keep the film consistent: three look frames; a turnaround sheet and a face
  for each character; establishing and reverse views for each location.
- **Keyframes** per shot: a first frame, plus a last frame when the camera moves. The prompt
  comes from the shot (framing, lens, angle, action, who is in frame and where, eyelines,
  wardrobe, props, lighting, mood) and the look bible. References: the blockout frame for
  composition, the character sheets, the location and a look frame.
- **Midjourney by hand** (no API key needed): every image has a "Prompt for Midjourney"
  button. Copy the prompt, download the references (each says how to attach it), and upload
  the result. It is saved as a new version, with the references it was made from.
- Several variants per image; click one to make it the hero. Keyframes go out of date when
  their blockout, a character sheet, the location or the look frame changes.
- Connected image models (Nano Banana, FLUX) plug into the same buttons once a key is
  added; the offline mock provider makes placeholders for testing.

## What Phase 1.5 adds

- **Scratch dialogue**, free and offline, in the Mac's own voices. Each character gets a
  different voice automatically; pick one in the Bible to change it. Delivery notes like
  "(whispering)" slow the reading down; "(shouting)" speeds it up.
- **Shot lengths from real readings**: reading a shot's lines retimes it to the reading plus a
  beat, so the cut plays at a believable pace. Locked scenes are never retimed. A retimed
  shot's board and blockout are marked out of date.
- **Storyboards**: a pencil sketch per shot drawn from the blockout staging, with a caption
  (shot, size, lens, move, action, first line). Or choose an image model (Nano Banana etc.).
- **Timed animatic** per scene or for the film: each shot shows its blockout if it has one,
  else its board, else a slate, with the scratch dialogue. Upload temp music in the Previs
  card and it plays under the dialogue.

## What Phase 2 adds

- **3D blockout in Blender**, free and local: each shot is staged from its shot list on a proxy
  set picked from the scene heading (diner, kitchen, office, car, street, parking lot, woods,
  rooftop, or a generic room or exterior).
  - Characters are mannequins that stand on marks named in the action ("behind the counter",
    "at the door"), sit, walk, reach and point, and keep their places from shot to shot.
    Voice-over speakers are left out of the set.
  - The camera follows the shot spec: size, lens, angle, side of the line, and moves such as
    push-in, pan, truck, crane and handheld. Over-the-shoulder shots sit behind the partner;
    walks are framed side-on.
  - Light comes from the time of day (CONTINUOUS scenes carry the previous time over) plus
    cues in the lighting notes.
- **Control passes** for the video models: depth, normals, a mask per character (stable
  colours), edges and OpenPose skeletons, plus the raw pose keypoints.
- **Open in Blender**: opens a copy of the shot's .blend. Save it, then use "Re-render from
  .blend" and your hand edits are picked up. Earlier versions are kept.
- The animatic uses blockout clips wherever a shot has one.
- Editing a shot marks its blockout out of date. A render takes about 25 seconds per 5-second
  shot at draft size (640 px); frames are deleted as soon as they are encoded.

## Layout

```
backend/   FastAPI app (shortfilm/), tests/
  shortfilm/api/        HTTP routes
  shortfilm/jobs/       queue, events, built-in jobs
  shortfilm/providers/  adapter interfaces, mock adapters, catalog, generation jobs
  shortfilm/video/      take prompts, model suggestions, takes, lip-sync
  shortfilm/audio/      voices, sounds and music
  shortfilm/edit/       the edit, rendering, exports, bringing an edit back
  shortfilm/qa/         measured checks, critics, reviews, refining
  shortfilm/assets.py   versioning, lineage, stale propagation
  shortfilm/costs.py    spend, reservations, budget checks
frontend/  React + Vite UI
```
