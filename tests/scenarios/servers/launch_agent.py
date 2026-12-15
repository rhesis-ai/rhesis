"""Start the travel agent (agents/travel-agent) on the SDK connector, for the full tier.

    python servers/launch_agent.py <port>

Takes the connector key from out/state/seed.json and the model keys from apps/backend/.env, and
sets every RHESIS_* variable itself, so the agent's own .env can't point it at another backend or
project. Prints no secret values.
"""

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent.parent


def backend_env(key):
    m = re.search(rf"^{key}=(.*)$", (REPO / "apps/backend/.env").read_text(), re.M)
    return m.group(1).strip().strip('"').strip("'") if m else ""


def main():
    port = sys.argv[1]
    state = json.loads((ROOT / "out/state/seed.json").read_text())
    env = {k: v for k, v in os.environ.items() if not k.startswith("RHESIS_")}
    env.update(
        {
            "RHESIS_API_KEY": state["tokens"]["K1"]["token"],
            "RHESIS_BASE_URL": os.environ["BACKEND_URL"],
            "RHESIS_ENVIRONMENT": "production",
            "RHESIS_PROJECT_ID": "",
            "RHESIS_CONNECTOR_DISABLED": "false",
            "GOOGLE_API_KEY": backend_env("GEMINI_API_KEY") or backend_env("GOOGLE_API_KEY"),
            "GEMINI_API_KEY": backend_env("GEMINI_API_KEY"),
            "TRAVEL_AGENT_MODEL": os.environ.get("TRAVEL_AGENT_MODEL", "gemini-2.5-flash"),
            "GOOGLE_APPLICATION_CREDENTIALS": "",
            "PYTHONUNBUFFERED": "1",
        }
    )
    print(f"launching the travel agent on {port}", flush=True)
    os.chdir(REPO / "agents/travel-agent")
    args = ["uv", "run", "python", "-m", "travel_agent", "--host", "127.0.0.1", "--port", port]
    os.execvpe(args[0], args, env)


if __name__ == "__main__":
    main()
