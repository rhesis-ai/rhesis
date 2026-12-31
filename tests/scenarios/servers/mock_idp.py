"""Local OpenID Connect provider for the release scenarios' SSO and API-client checks (IDP_PORT).

    POST /next-login {"email", "name"}   who the next sign-in at /authorize is, set by the scenario
    POST /mint {"sub", "email", "azp", "aud"}   a signed access token, the subject token an API
                                               client trades at /auth/token-exchange

/authorize signs that person in at once (no login page) and redirects back with a code; /token
answers with an RS256 ID token carrying the nonce. The key is made on the first start,
kept in out/keys and published at /jwks. Issuer: http://localhost:IDP_PORT (plain http is allowed
for localhost on a dev stack).
"""

import os
import secrets
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import jwt
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import RedirectResponse
from jwt.algorithms import RSAAlgorithm
from pydantic import BaseModel

PORT = int(os.environ["IDP_PORT"])
ISSUER = f"http://localhost:{PORT}"
KEY_FILE = Path(__file__).resolve().parent.parent / "out" / "keys" / "mock_idp.pem"


def signing_key() -> rsa.RSAPrivateKey:
    """The same key every start: the backend caches it, and fetches a new one at most every 5
    minutes, so a new key would fail a run started soon after another."""
    if KEY_FILE.exists():
        return serialization.load_pem_private_key(KEY_FILE.read_bytes(), password=None)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.touch(mode=0o600)
    KEY_FILE.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return key


KEY = signing_key()
# Named after the key, so a backend that cached another one fetches again.
KID = f"scenarios-{KEY.public_key().public_numbers().n % 16**8:08x}"

# Only the app under test on this machine signs in here.
LOCAL_HOSTS = {"localhost", "127.0.0.1"}
app = FastAPI()
next_login: dict = {}
codes: dict[str, dict] = {}


def sign(claims: dict) -> str:
    now = int(time.time())
    body = {"iss": ISSUER, "iat": now, "exp": now + 600, "jti": uuid.uuid4().hex, **claims}
    return jwt.encode(body, KEY, algorithm="RS256", headers={"kid": KID})


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/.well-known/openid-configuration")
def discovery():
    return {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/authorize",
        "token_endpoint": f"{ISSUER}/token",
        "jwks_uri": f"{ISSUER}/jwks",
        "response_types_supported": ["code"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }


@app.get("/jwks")
def jwks():
    key = RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
    return {"keys": [{**key, "kid": KID, "use": "sig", "alg": "RS256"}]}


class Login(BaseModel):
    email: str
    name: str = "Scenario SSO User"


@app.post("/next-login")
def set_next_login(login: Login):
    next_login.update(login.model_dump())
    return {"ok": True}


@app.get("/authorize")
def authorize(client_id: str, redirect_uri: str, state: str, nonce: str = ""):
    if not next_login:
        raise HTTPException(400, "no login set: POST /next-login first")
    if urlsplit(redirect_uri).hostname not in LOCAL_HOSTS:
        raise HTTPException(400, "redirect_uri must be on this machine")
    code = secrets.token_urlsafe(16)
    codes[code] = {"client_id": client_id, "nonce": nonce, **next_login}
    return RedirectResponse(f"{redirect_uri}?{urlencode({'code': code, 'state': state})}")


@app.post("/token")
def token(code: str = Form(...), client_id: str = Form(...)):
    grant = codes.pop(code, None)
    if not grant or grant["client_id"] != client_id:
        raise HTTPException(400, "invalid_grant")
    claims = {
        "sub": f"sc-{grant['email']}",
        "aud": client_id,
        "email": grant["email"],
        "email_verified": True,
        "name": grant["name"],
        "nonce": grant["nonce"],
    }
    return {
        "id_token": sign(claims),
        "access_token": secrets.token_urlsafe(16),
        "token_type": "Bearer",
    }


class Mint(BaseModel):
    sub: str
    email: str
    azp: str
    aud: str


@app.post("/mint")
def mint(body: Mint):
    return {"token": sign(body.model_dump())}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
