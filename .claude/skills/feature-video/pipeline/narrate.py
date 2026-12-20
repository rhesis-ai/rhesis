"""Synthesize every line in a project's script.json.

    narrate.py <project-dir> [--force] [scene-id ...]

Writes vo/<id>.wav per scene plus vo/outro.wav. A line already recorded is left
alone unless --force or its id is named, so re-running after a wording change
only pays for the line that changed.
"""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tts import say

#: British English, because an American read sounds wrong for this audience.
#: A project overrides it with a "voice" key in its script.json.
DEFAULT_VOICE = "en-GB-Chirp3-HD-Zephyr"


def _stereo_48k(path: Path) -> None:
    """The API returns mono LINEAR16, which ffmpeg will not take cleanly."""
    tmp = path.with_suffix(".tmp.wav")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(path),
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(tmp),
        ],
        check=True,
    )
    tmp.replace(path)


def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit("usage: narrate.py <project-dir> [--force] [scene-id ...]")
    project = Path(argv[0]).resolve()
    force = "--force" in argv[1:]
    wanted = {a for a in argv[1:] if not a.startswith("--")}

    script = json.loads((project / "script.json").read_text())
    voice = script.get("voice", DEFAULT_VOICE)
    lines = [(s["id"], s["vo"]) for s in script["scenes"]]
    lines.append(("outro", script["outro"]["vo"]))

    out = project / "vo"
    out.mkdir(exist_ok=True)
    for name, text in lines:
        path = out / f"{name}.wav"
        if wanted and name not in wanted:
            continue
        if path.exists() and not force and not wanted:
            continue
        print(f"{name}: {text[:60]}...")
        say(text, voice, str(path))
        _stereo_48k(path)
    print(f"Narration in {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
