"""migrate.sh's app-role check, run against a fake psql and alembic."""

import os
import stat
import subprocess
from pathlib import Path

import pytest

MIGRATE_SH = Path(__file__).resolve().parents[2] / "apps" / "backend" / "migrate.sh"

# The lookup query comes on stdin; the role script comes with -f.
FAKE_PSQL = """#!/bin/bash
for arg in "$@"; do
    if [ "$arg" = "-f" ]; then
        echo create >> "$CALLS"
        [ "$ROLE_EXISTS" = "1" ] && { echo 'ERROR:  role "app" already exists' >&2; exit 1; }
        exit 0
    fi
    case "$arg" in -c|-tAc) exit 0 ;; esac
done
cat > /dev/null
echo 'WARNING:  database "db" has a collation version mismatch' >&2
[ "$ROLE_EXISTS" = "1" ] && echo 1
exit 0
"""


def _write_exe(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.mark.parametrize("role_exists", [True, False])
def test_role_check_ignores_server_warnings(tmp_path: Path, role_exists: bool) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_exe(bin_dir / "psql", FAKE_PSQL)
    _write_exe(bin_dir / "alembic", "#!/bin/bash\nexit 0\n")
    calls = tmp_path / "calls"
    calls.touch()

    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "BACKEND_ENV": "local",
        "DB_HOST": "localhost",
        "DB_NAME": "db",
        "ADMIN_DB_USER": "admin",
        "ADMIN_DB_PASS": "x",
        "APP_DB_USER": "app",
        "APP_DB_PASS": "y",
        "CALLS": str(calls),
        "ROLE_EXISTS": "1" if role_exists else "0",
    }
    result = subprocess.run(
        ["bash", str(MIGRATE_SH)], env=env, capture_output=True, text=True, timeout=30
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert ("create" in calls.read_text()) is not role_exists
