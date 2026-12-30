// Renders the title card, the closing card and one lower third per scene, using
// the real brand woff2 files so the inserts carry the typeface, not a lookalike.
import fs from 'fs';
import path from 'path';

// Everything resolves from this file, so the skill works in any checkout or worktree.
// argv[2] is the project directory holding script.json; inserts land in its inserts/.
const HERE = path.dirname(new URL(import.meta.url).pathname);
const REPO = path.resolve(HERE, '../../../..');
const PROJECT = path.resolve(process.argv[2] ?? '.');

const { chromium } = await import(
  `file://${REPO}/apps/frontend/node_modules/playwright/index.mjs`
);

const FONTS = `${REPO}/docs/src/public/fonts`;
const PALETTE_SRC = `${REPO}/apps/frontend/src/styles/brand-palette.ts`;
const MARK = `file://${REPO}/apps/frontend/public/logos/rhesis-logo-favicon.svg`;
const OUT = path.join(PROJECT, 'inserts');
fs.mkdirSync(OUT, { recursive: true });

function pick(src, label, re) {
  const found = src.match(re);
  // Fail loudly: a silent fallback would leave the video on last year's brand.
  if (!found) throw new Error(`no ${label} in brand-palette.ts, update the pattern`);
  return found[1].toLowerCase();
}

/** MUI's lighten: every channel moves that fraction of the way to white. */
const lighten = (hex, k) =>
  '#' +
  [1, 3, 5]
    .map(i => parseInt(hex.slice(i, i + 2), 16))
    .map(c =>
      Math.round(c + (255 - c) * k)
        .toString(16)
        .padStart(2, '0')
    )
    .join('');

// Read from the frontend's own palette, so a rebrand reaches the video rather
// than leaving it on a copy nobody remembers to update.
function palette() {
  const src = fs.readFileSync(PALETTE_SRC, 'utf8');
  const blue = pick(src, 'primary', /RHESIS_PRIMARY\s*=\s*'(#[0-9a-f]{6})'/i);
  return {
    blue,
    'blue-dark': pick(
      src,
      'dark blue',
      /main:\s*RHESIS_PRIMARY_AA,\s*mainHover:\s*'(#[0-9a-f]{6})'/i
    ),
    'blue-light': pick(src, 'light blue', /onSurface:\s*mode === 'light'[^;]*?'(#[0-9a-f]{6})'/i),
    orange: pick(src, 'secondary', /main:\s*'(#[0-9a-f]{6})',\s*onSurface/i),
    yellow: pick(src, 'accent yellow', /mainHover:\s*'(#[0-9a-f]{6})',\s*contrastText:\s*'/i),
    ink: pick(src, 'ink', /hoverContrastText:\s*'(#[0-9a-f]{6})'/i),
    // The designed light surface, which brand-palette records as lighten(primary, 0.95).
    surface: lighten(blue, 0.95),
  };
}

const vars = Object.entries(palette())
  .map(([k, v]) => `--${k}: ${v};`)
  .join('\n        ');

const shell = fs
  .readFileSync(path.join(HERE, 'inserts.html'), 'utf8')
  .replaceAll('FONTS/', `file://${FONTS}/`)
  .replace('/* PALETTE */', vars);
const script = JSON.parse(
  fs.readFileSync(path.join(PROJECT, 'script.json'), 'utf8')
);

const page_of = body => shell.replace('<body></body>', `<body>${body}</body>`);

const card = (title, sub) => `
  <div class="card">
    <div class="brand"><img src="${MARK}" alt="" /><span>Rhesis AI</span></div>
    <h1>${title}</h1>
    <div class="rule"></div>
    <p>${sub}</p>
  </div>`;

// One slide, drawn `reveal` times: an opaque base with every point hidden, then
// one transparent layer per point. Hiding keeps the layout identical across all
// of them, so the layers line up exactly when ffmpeg stacks them.
const slide = (sl, show) => {
  const ghost = i => (i === show ? '' : ' ghost');
  const items = sl.points
    .map((p, i) => `<li class="l${ghost(i)}">${p}</li>`)
    .join('');
  const n = sl.points.length;
  return `
  <div class="slide${show === null ? '' : ' bare'}">
    <h2${show === null ? '' : ' class="ghost"'}>${sl.heading}</h2>
    <div class="rule"${show === null ? '' : ' style="visibility:hidden"'}></div>
    <ul>${items}</ul>
    <div class="closer${ghost(n)}">${sl.closer}</div>
  </div>`;
};

const lower = (step, label) => `
  <div class="lower"><div class="bar"></div>
    <div class="body"><div class="step">${step}</div><div class="label">${label}</div></div>
  </div>`;

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });

// Navigate to a real file:// page rather than setContent: an about:blank
// document is not allowed to fetch the file:// font files.
const TMP = path.join(OUT, '_frame.html');

async function shoot(name, body, transparent) {
  fs.writeFileSync(TMP, page_of(body));
  await page.goto(`file://${TMP}`, { waitUntil: 'load' });
  await page.evaluate(() => document.fonts.ready.then(() => true));
  await page.screenshot({
    path: path.join(OUT, `${name}.png`),
    omitBackground: transparent,
  });
}

await shoot('title', card(script.title, script.subtitle), false);
await shoot('outro', card(script.outro.insert, script.outro.subtitle ?? 'Available now'), false);

// The opening scene is the slide, so the numbered steps cover the rest.
const stepped = script.scenes.filter(s => !s.slide);
for (const [i, s] of stepped.entries()) {
  await shoot(s.id, lower(`Step ${i + 1} of ${stepped.length}`, s.insert), true);
}

for (const s of script.scenes.filter(s => s.slide)) {
  await shoot(`${s.id}_base`, slide(s.slide, null), false);
  for (let k = 0; k <= s.slide.points.length; k++) {
    await shoot(`${s.id}_r${k}`, slide(s.slide, k), true);
  }
}

await browser.close();
console.log(fs.readdirSync(OUT).join(' '));
