"""Synthesizes a line with a Chirp 3 HD voice via the Cloud TTS REST API."""

import base64
import functools
import json
import os
import subprocess
import sys
import urllib.request

URL = "https://texttospeech.googleapis.com/v1/text:synthesize"


@functools.cache
def project():
    """The project billed for the call. Set TTS_PROJECT to override gcloud's own."""
    chosen = os.environ.get("TTS_PROJECT")
    if chosen:
        return chosen
    return subprocess.run(
        ["gcloud", "config", "get-value", "project"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def token():
    return subprocess.run(
        ["gcloud", "auth", "print-access-token"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def say(text, voice, out, rate=None):
    audio = {"audioEncoding": "LINEAR16", "sampleRateHertz": 48000}
    if rate:
        audio["speakingRate"] = rate
    body = json.dumps(
        {
            "input": {"text": text},
            # The locale has to match the voice, or the API refuses it.
            "voice": {"languageCode": "-".join(voice.split("-")[:2]), "name": voice},
            "audioConfig": audio,
        }
    ).encode()
    req = urllib.request.Request(
        URL,
        data=body,
        headers={
            "Authorization": f"Bearer {token()}",
            "x-goog-user-project": project(),
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req) as r:
        data = json.load(r)
    with open(out, "wb") as f:
        f.write(base64.b64decode(data["audioContent"]))


if __name__ == "__main__":
    say(sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]) if len(sys.argv) > 4 else None)
