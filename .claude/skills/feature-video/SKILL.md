---
name: feature-video
description: Make a Rhesis feature highlight video. Covers the house style, the narration rules, and a pipeline that records the real app, renders brand inserts, synthesizes a voiceover and assembles the cut. Use when asked to produce, change or restyle a feature video or product demo clip.
---

# Feature highlight videos

A short narrated video showing one feature of the platform working in the real app.

## Format

1280x800, 30fps, h264 video and aac audio, roughly 60 to 90 seconds. Narration throughout,
no music bed.

## Shape

1. A title card naming the feature.
2. An opening passage setting up the problem, its talking points appearing one at a time
   as they are spoken.
3. Recorded scenes of the real product, each carrying a lower third naming what is shown.
4. A closing card.

## Rules that are not negotiable

- **Footage comes from the real running app.** Never a mockup, never a reconstruction.
- **The narration may only describe what is visibly on screen at that moment.** If the
  footage shows an empty table, do not talk about the numbers that would be in it. This
  rule has forced a rewrite before and matters more than any individual line.
- **Write the narration first, then cut the picture to it.**
- **The repo is public and these videos are customer-facing.** No customer names anywhere,
  in footage, narration, inserts, seeded data or filenames. Use generic demo data, and film
  against a database you seeded, never one holding real work.
- **The picture always outlasts the voice.** Every scene runs the longer of its footage or
  its narration plus about 1.4 seconds, with the last frame cloned to fill the gap, so a
  longer line stretches its scene instead of rushing the read.

## Voice and narration

Google Cloud Text-to-Speech, voice `en-GB-Chirp3-HD-Zephyr`, which a project changes
with a `voice` key in its `script.json`. It bills whichever project
`gcloud config get-value project` reports, so point `TTS_PROJECT` at one that has the
Text-to-Speech API enabled if your current one does not. British English, because an
American read sounds wrong for an international audience.

Plain language, short sentences, everyday words. Say what the thing does. No marketing
vocabulary, nothing like "seamless", "powerful" or "unlock". Avoid em dashes.

Two traps. The request's `languageCode` must match the voice name's locale or the API
returns 400. The API returns mono LINEAR16, which has to become 48 kHz stereo `pcm_s16le`
before ffmpeg will take it. `pipeline/narrate.py` handles both.

The same 30 Chirp3-HD voices exist under identical names across en-GB, en-US, en-AU and
en-IN, so changing accent is a prefix change.

## Look

**Logo.** The circular platypus head at `apps/frontend/public/logos/rhesis-logo-favicon.svg`,
on the title and closing cards only, centred above the title with "Rhesis AI" beside it in
Sora 600. Never on a lower third or over footage, where it competes with the UI. Do not use
the full horizontal lockup: its white variant flattens the platypus into an unreadable
shape, and the colour variant is too wide to sit above a title.

**Colour.** `render-inserts.mjs` reads the colours out of
`apps/frontend/src/styles/brand-palette.ts` and injects them as CSS variables, so a rebrand
reaches the video instead of leaving it on a stale copy. It throws rather than falling back if
a colour is not where it expects, which is the point. The primary blue carries the cards, the
secondary orange the accent rule under a title, the left bar on a lower third and the bullet
dots, and the yellow is for rare highlights. Full-frame cards use a diagonal gradient from the
dark blue through the primary to the light blue, with a soft white radial wash off one corner,
so they do not read as flat slides.

**Type.** Sora for headings and labels, Geist for body, Geist Mono for small uppercase step
labels. The real files are in `docs/src/public/fonts/`. Inserts are rendered as HTML through
headless Chromium from a real `file://` URL so those files are actually used. An
`about:blank` page cannot fetch local fonts and falls back to Helvetica silently, so the
brand typeface disappears with no error.

**Lower thirds.** A white card bottom left, a secondary-orange bar down its left edge, a
soft shadow. Inside, a small uppercase step label in Geist Mono and the primary blue, then the scene name
in Sora 600 and ink. It wakes a beat after the cut, holds about four seconds, then fades, so
it names the scene without sitting over the whole thing. Only recorded scenes are numbered,
so a drawn opening takes no number.

**Talking points.** One opaque base plus one transparent layer per point, each rendered from
the same markup with the other elements `visibility: hidden` so every layer shares one layout
and stacks exactly. Each fades in over about 0.45 seconds, timed from where its phrase falls
in the spoken line and nudged slightly early so the words are already there as they are said.
Those times are data in `script.json`, so retiming is a number change.

## Making one

Work in a gitignored folder, `playground/<feature>-video/`. It needs `script.json` and a
`scenes/` directory; the pipeline writes `inserts/`, `vo/`, `work/` and `out/` beside them.

```bash
SKILL=.claude/skills/feature-video/pipeline
PROJECT=playground/my-feature-video

# 1. Record the real app into $PROJECT/scenes/<id>.webm, one file per scene.
#    Playwright with recordVideo, viewport 1280x800. Seed the data first and wait
#    for it to render before rolling, so no scene opens on a spinner.

# 2. Narration. Only lines without a wav are synthesized unless you pass --force.
python3 $SKILL/narrate.py $PROJECT

# 3. Inserts: title card, closing card, one lower third per scene, slide layers.
node $SKILL/render-inserts.mjs $PROJECT

# 4. Assemble.
bash $SKILL/assemble.sh $PROJECT
```

Each stage is re-runnable on its own, and a rebuild with no edits reproduces the same file.
To change wording, edit `script.json`, re-run `narrate.py $PROJECT <scene-id>`, then
`assemble.sh`.

### script.json

`slug` names the output file. Each scene needs `id`, `insert` (its lower third) and `vo`.
A scene with `slide` is drawn rather than filmed and takes no number and no `.webm`. A scene
that opens on a spinner can set `head` to trim seconds off its front.

```json
{
  "slug": "rhesis-my-feature",
  "title": "My feature",
  "subtitle": "One line on what it does",
  "scenes": [
    {
      "id": "s1",
      "insert": "The problem",
      "vo": "Spoken line that sets up the problem.",
      "slide": {
        "heading": "What makes this hard",
        "points": ["First point", "Second point"],
        "closer": "The line that lands last",
        "reveal": [2.65, 3.95, 4.8]
      }
    },
    { "id": "s2", "insert": "Do the thing", "vo": "What this scene shows.", "head": 1.5 }
  ],
  "outro": { "insert": "My feature", "vo": "My feature. Available now in Rhesis." }
}
```

`reveal` holds one time per point plus one for the closer.

## Checks before calling it done

- Watch it. Every sentence must describe what is on screen as it is said.
- No customer or real-account data in any frame, including sidebars and project pickers.
- The last word of the closing line is not clipped.
- `ffprobe` reports 1280x800, 30fps, h264 and aac.
