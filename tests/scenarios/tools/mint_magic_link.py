"""Mint the magic-link token an invitation email would carry, for a local user (U1).

    cd apps/backend
    uv run --env-file .env python ../../tests/scenarios/tools/mint_magic_link.py <user_id> <email>

Local stack only: the suite never sends the invite, it signs the same token the email would hold
and logs in through /auth/magic-link. Prints only the token, which the suite reads and never logs.
"""

import sys

from rhesis.backend.app.auth.token_utils import create_magic_link_token

print(create_magic_link_token(user_id=sys.argv[1], email=sys.argv[2], expire_minutes=15))
