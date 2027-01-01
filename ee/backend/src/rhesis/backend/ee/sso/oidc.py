"""Generic OIDC Authentication Provider for per-org SSO.

NOT registered in ProviderRegistry -- instantiated per-request by the SSO router
with the org's SSOConfig. Works with any OIDC-compliant IdP (Keycloak, Okta, Azure AD).
"""

import asyncio
import logging
import time
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple, Union
from urllib.parse import urlencode

import jwt as pyjwt

from rhesis.backend.app.auth.constants import AuthProviderType
from rhesis.backend.app.auth.oauth_state import sign_state, verify_state
from rhesis.backend.app.auth.providers.base import AuthProvider, AuthUser
from rhesis.backend.app.utils.ssrf_http_client import (
    SafeHttpClient,
    SSRFError,
    validate_endpoint_origin,
)
from rhesis.backend.ee.sso.schemas import GROUPS_UNAVAILABLE, SSOConfig

#: Keeps SSO state keyed apart from other OAuth flows. The value reproduces the
#: original ``sso-state-`` derivation exactly, so logins already in flight when
#: this shipped stay valid.
SSO_STATE_PURPOSE = "sso"

logger = logging.getLogger(__name__)

_OIDC_METADATA_CACHE: Dict[str, Tuple[dict, float]] = {}
_JWKS_CACHE: Dict[str, Tuple[dict, float]] = {}
_JWKS_REFRESH_COOLDOWN: Dict[str, float] = {}
_CACHE_LOCK = asyncio.Lock()

METADATA_TTL = 3600  # 1 hour
JWKS_TTL = 3600
JWKS_REFRESH_COOLDOWN_SECONDS = 300  # 5 minutes
CLOCK_SKEW_SECONDS = 30
STATE_MAX_AGE_SECONDS = 300  # 5 minutes

#: Asymmetric algorithms accepted on any OIDC token (ID token or access
#: token) we verify. **Never** include ``"none"`` or any ``"HS*"``
#: variant: an attacker who knows the JWKS modulus could sign an HS256
#: JWT using the modulus as the HMAC key, and PyJWT would happily verify
#: it (algorithm-confusion attack). The allowlist is set by the caller
#: of :func:`verify_oidc_jwt`, never derived from the token header.
OIDC_ALLOWED_ALGORITHMS = ("RS256", "RS384", "RS512", "ES256", "ES384")


class SubjectTokenError(Exception):
    """Raised by :func:`verify_oidc_jwt` when a subject token is rejected.

    Carries a stable ``reason_code`` string so callers can map errors to
    RFC 6749 response codes (``invalid_grant`` vs ``temporarily_unavailable``)
    and emit it into audit events without leaking validator internals
    into HTTP response bodies.

    Reason codes are defined in :data:`SUBJECT_TOKEN_REASON_CODES` so the
    audit-log scrubber can verify the set is bounded.
    """

    def __init__(self, reason_code: str, message: str = ""):
        self.reason_code = reason_code
        super().__init__(message or reason_code)


SUBJECT_TOKEN_REASON_CODES = frozenset(
    {
        "missing_alg",
        "alg_not_allowed",
        "missing_kid",
        "no_matching_key",
        "issuer_mismatch",
        "audience_mismatch",
        "expired",
        "invalid_signature",
        "invalid_token",
        "jwks_unavailable",
    }
)


def verify_oidc_jwt(
    token: str,
    *,
    issuer: str,
    jwks: dict,
    audience: Optional[Union[str, Iterable[str]]] = None,
    leeway: int = CLOCK_SKEW_SECONDS,
) -> dict:
    """Verify an OIDC JWT (ID token or access token) and return its claims.

    This helper is the only sanctioned entry point for validating an
    IdP-signed JWT in the codebase. Both the SSO callback (verifying
    an ID token) and the token-exchange endpoint (verifying a subject
    access token) go through here, so the security checks are applied
    in exactly one place.

    Hard requirements (each maps to a security item in the plan):

    - **Algorithm pinning (S13).** ``algorithms`` is fixed to
      :data:`OIDC_ALLOWED_ALGORITHMS` -- never derived from the token
      header. ``alg=none`` and any ``HS*`` family are rejected before
      the signature is even attempted.
    - **Header preflight.** ``alg`` and ``kid`` are both required.
      Keycloak always emits ``kid``; absence is treated as suspicious
      because every validator-confusion exploit starts with a header
      the validator does not expect.
    - **Issuer match.** ``iss`` claim must equal *issuer* exactly --
      never ``startswith``. A trailing-slash difference between the
      org's ``SSOConfig.issuer_url`` and the IdP's actual ``iss`` is
      a configuration bug to surface, not a check to weaken.
    - **Audience.** When *audience* is provided we enforce it; when
      not, we skip the check. Subject access tokens may not always
      carry an aud, and forcing one would lock out otherwise correct
      Keycloak realm configurations. The caller decides.
    - **Clock skew.** ``leeway`` defaults to
      :data:`CLOCK_SKEW_SECONDS` (30s) so a slightly fast or slow IdP
      clock does not cause spurious ``expired`` rejections.
    - **JWKS rotation.** When the header ``kid`` is not in the
      supplied *jwks*, this helper raises ``no_matching_key`` and lets
      the caller (the token-exchange orchestrator) decide whether to
      force-refresh the JWKS and retry. Doing the retry here would
      need a callback wired through every call site and would be
      easier to mis-wire (e.g. forgetting the per-issuer cooldown).

    Failure mode contract: on any rejection a
    :class:`SubjectTokenError` is raised with one of
    :data:`SUBJECT_TOKEN_REASON_CODES`. This contract is what lets the
    token-exchange orchestrator emit a useful audit reason without
    leaking validator internals into the HTTP response body.
    """

    try:
        header = pyjwt.get_unverified_header(token)
    except pyjwt.InvalidTokenError as exc:
        raise SubjectTokenError("invalid_token", str(exc)) from exc

    alg = header.get("alg")
    if not alg:
        raise SubjectTokenError("missing_alg", "JWT header missing alg")
    if str(alg).lower() == "none" or alg not in OIDC_ALLOWED_ALGORITHMS:
        # Reject before fetching keys so an attacker can probe with
        # ``alg=none`` without triggering an outbound JWKS roundtrip.
        raise SubjectTokenError("alg_not_allowed", f"alg={alg!r} not in allowlist")

    kid = header.get("kid")
    if not kid:
        raise SubjectTokenError("missing_kid", "JWT header missing kid")

    return _decode_with_jwks(
        token,
        kid=kid,
        jwks=jwks,
        issuer=issuer,
        audience=audience,
        leeway=leeway,
    )


def _select_signing_key(jwks: dict, kid: str):
    """Return the signing key matching *kid* in *jwks*, or ``None``."""
    from jwt.algorithms import ECAlgorithm, RSAAlgorithm

    for key_data in jwks.get("keys", []):
        if key_data.get("kid") != kid:
            continue
        kty = key_data.get("kty")
        if kty == "RSA":
            return RSAAlgorithm.from_jwk(key_data)
        if kty == "EC":
            return ECAlgorithm.from_jwk(key_data)
        # Unknown key type: do not silently fall through to the next
        # entry. An IdP that mixes a supported and unsupported key
        # under the same kid is misconfigured -- surface that.
        raise SubjectTokenError(
            "no_matching_key",
            f"unsupported JWK kty={kty!r} for kid={kid!r}",
        )
    return None


def _decode_with_jwks(
    token: str,
    *,
    kid: str,
    jwks: dict,
    issuer: str,
    audience: Optional[Union[str, Iterable[str]]],
    leeway: int,
) -> dict:
    """Inner helper: pick the key for *kid* in *jwks* and decode.

    On a JWKS cache miss we raise ``no_matching_key`` and let the
    caller decide whether to force-refresh the JWKS and retry; the
    retry policy depends on per-issuer cooldown state we deliberately
    don't reach into from here.
    """

    signing_key = _select_signing_key(jwks, kid)
    if signing_key is None:
        raise SubjectTokenError("no_matching_key", f"no JWK for kid={kid!r}")

    decode_options: Dict[str, Any] = {
        "verify_exp": True,
        "verify_iat": True,
        "verify_iss": True,
    }
    if audience is None:
        decode_options["verify_aud"] = False
    else:
        decode_options["verify_aud"] = True

    try:
        claims = pyjwt.decode(
            token,
            signing_key,
            algorithms=list(OIDC_ALLOWED_ALGORITHMS),
            options=decode_options,
            audience=audience,
            issuer=issuer,
            leeway=leeway,
        )
    except pyjwt.ExpiredSignatureError as exc:
        raise SubjectTokenError("expired", str(exc)) from exc
    except pyjwt.InvalidAudienceError as exc:
        raise SubjectTokenError("audience_mismatch", str(exc)) from exc
    except pyjwt.InvalidIssuerError as exc:
        raise SubjectTokenError("issuer_mismatch", str(exc)) from exc
    except pyjwt.InvalidSignatureError as exc:
        raise SubjectTokenError("invalid_signature", str(exc)) from exc
    except pyjwt.InvalidTokenError as exc:
        raise SubjectTokenError("invalid_token", str(exc)) from exc

    return claims


def create_signed_state(
    org_id: str,
    nonce: str,
    return_to: str = "/architect",
) -> str:
    """Sign the SSO login context into an OAuth ``state`` parameter."""
    return sign_state(
        {"org_id": org_id, "nonce": nonce, "return_to": return_to},
        purpose=SSO_STATE_PURPOSE,
    )


def verify_signed_state(state: str) -> dict:
    """Return the payload of a valid SSO state, or raise ``ValueError``."""
    return verify_state(
        state,
        purpose=SSO_STATE_PURPOSE,
        max_age_seconds=STATE_MAX_AGE_SECONDS,
    )


_VERIFIED_STRINGS = frozenset({"true", "1", "yes"})


def email_marked_unverified(claims: Mapping[str, Any]) -> bool:
    """True when the IdP sends an ``email_verified`` claim that is not a clear yes.

    A missing claim is accepted: many enterprise IdPs omit it, and the org that
    configured the IdP vouches for its users (domain allowlist, org-scoped lookup).
    The spec says boolean, but some IdPs send strings or 0/1.
    """
    value = claims.get("email_verified")
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() not in _VERIFIED_STRINGS
    # True == 1, so this accepts True and 1 and rejects every other value.
    return value != 1


def _claim_missing(claims: Mapping[str, Any], path: Union[str, Iterable[str]]) -> bool:
    node: Any = claims
    for segment in [path] if isinstance(path, str) else path:
        if not isinstance(node, Mapping) or segment not in node:
            return True
        node = node[segment]
    return False


class SSOAuthError(ValueError):
    """An IdP answer Rhesis can't sign in with, and the reason the person is told."""

    def __init__(self, reason_code: str, message: str):
        self.reason_code = reason_code
        super().__init__(message)


class OIDCProvider(AuthProvider):
    """Generic OIDC provider instantiated per-request with org-specific config.

    All outbound HTTP is routed through SafeHttpClient for SSRF protection.
    PKCE (S256) is mandatory for all flows.
    """

    def __init__(self, sso_config: SSOConfig):
        self._config = sso_config
        self._http = SafeHttpClient(verify_ssl=not sso_config.allow_insecure_tls)

    @property
    def name(self) -> str:
        return "oidc"

    @property
    def display_name(self) -> str:
        return "SSO"

    @property
    def is_enabled(self) -> bool:
        return self._config.enabled

    @property
    def is_oauth(self) -> bool:
        return True

    async def _get_oidc_metadata(self) -> dict:
        """Fetch and cache OIDC discovery metadata for the issuer."""
        issuer = self._config.issuer_url
        now = time.time()

        cached = _OIDC_METADATA_CACHE.get(issuer)
        if cached and (now - cached[1]) < METADATA_TTL:
            return cached[0]

        async with _CACHE_LOCK:
            # Double-check after acquiring lock (another coroutine may have filled it)
            cached = _OIDC_METADATA_CACHE.get(issuer)
            if cached and (now - cached[1]) < METADATA_TTL:
                return cached[0]

            discovery_url = f"{issuer}/.well-known/openid-configuration"
            try:
                resp = await self._http.get(discovery_url)
                resp.raise_for_status()
                metadata = resp.json()
            except SSRFError:
                raise
            except Exception as e:
                logger.error("OIDC discovery failed for %s: %s", issuer, type(e).__name__)
                raise ValueError(f"OIDC discovery failed for issuer: {issuer}")

            _OIDC_METADATA_CACHE[issuer] = (metadata, now)
            return metadata

    async def _get_jwks(self, force_refresh: bool = False) -> dict:
        """Fetch and cache JWKS for the issuer with refresh-on-failure and cooldown."""
        issuer = self._config.issuer_url
        now = time.time()

        if not force_refresh:
            cached = _JWKS_CACHE.get(issuer)
            if cached and (now - cached[1]) < JWKS_TTL:
                return cached[0]

        # Resolve metadata BEFORE acquiring _CACHE_LOCK. _get_oidc_metadata
        # acquires the same lock when it has to fetch, so doing it inside
        # this critical section deadlocks on a cold cache. The metadata
        # cache check + fetch are themselves serialised by the inner
        # acquire, so concurrent callers will still coalesce on a single
        # discovery request. The lock acquired below is only for the JWKS
        # cache + cooldown invariants.
        metadata = await self._get_oidc_metadata()
        jwks_uri = metadata.get("jwks_uri")
        if not jwks_uri:
            raise ValueError("OIDC metadata missing jwks_uri")
        validate_endpoint_origin(jwks_uri, issuer)

        async with _CACHE_LOCK:
            # Double-check after acquiring lock
            if not force_refresh:
                cached = _JWKS_CACHE.get(issuer)
                if cached and (now - cached[1]) < JWKS_TTL:
                    return cached[0]

            if force_refresh:
                last_refresh = _JWKS_REFRESH_COOLDOWN.get(issuer, 0)
                if now - last_refresh < JWKS_REFRESH_COOLDOWN_SECONDS:
                    logger.warning(
                        "JWKS refresh cooldown active for %s, using cached keys",
                        issuer,
                    )
                    cached = _JWKS_CACHE.get(issuer)
                    if cached:
                        return cached[0]
                    raise ValueError("No cached JWKS available and refresh is on cooldown")

            try:
                resp = await self._http.get(jwks_uri)
                resp.raise_for_status()
                jwks = resp.json()
            except SSRFError:
                raise
            except Exception as e:
                logger.error("JWKS fetch failed for %s: %s", issuer, type(e).__name__)
                raise ValueError(f"JWKS fetch failed for issuer: {issuer}")

            _JWKS_CACHE[issuer] = (jwks, now)
            if force_refresh:
                _JWKS_REFRESH_COOLDOWN[issuer] = now

            return jwks

    def _validate_id_token(self, id_token: str, jwks: dict, nonce: str) -> dict:
        """Validate an ID token against the issuer's JWKS.

        Routes through :func:`verify_oidc_jwt` so SSO callback validation
        and token-exchange subject-token validation share exactly the
        same algorithm allowlist, header preflight, and JWKS lookup.
        Without that, two parallel implementations would drift and one
        could silently weaken (e.g. by accepting ``alg=none``).

        Adds the OIDC-specific ``nonce`` check on top -- the shared
        helper has no opinion about nonces because token-exchange
        subject tokens don't carry one.
        """
        try:
            claims = verify_oidc_jwt(
                id_token,
                issuer=self._config.issuer_url,
                jwks=jwks,
                audience=self._config.client_id,
                leeway=CLOCK_SKEW_SECONDS,
            )
        except SubjectTokenError as exc:
            # Preserve the existing error type for callers of this
            # method (the SSO router catches ValueError / SSRFError).
            # The SubjectTokenError reason_code is logged for forensics.
            logger.warning(
                "ID token validation failed: reason=%s",
                exc.reason_code,
            )
            raise ValueError(f"ID token validation failed: {exc.reason_code}") from exc

        if nonce and claims.get("nonce") != nonce:
            raise ValueError("ID token nonce mismatch")

        return claims

    async def get_authorization_url(
        self,
        request: Any,
        redirect_uri: str,
        org_id: str = "",
        code_verifier: str = "",
        code_challenge: str = "",
        nonce: str = "",
        return_to: str = "/architect",
        switch_account: bool = False,
    ) -> str:
        """Build the IdP authorization URL with PKCE and signed state."""
        if not self.is_enabled:
            raise ValueError("SSO is not enabled for this organization")

        metadata = await self._get_oidc_metadata()
        auth_endpoint = metadata.get("authorization_endpoint")
        if not auth_endpoint:
            raise ValueError("OIDC metadata missing authorization_endpoint")

        validate_endpoint_origin(auth_endpoint, self._config.issuer_url)

        state = create_signed_state(org_id, nonce, return_to)

        params = {
            "response_type": "code",
            "client_id": self._config.client_id,
            "redirect_uri": redirect_uri,
            "scope": self._config.scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if switch_account:
            # Without it the provider signs the same account straight back in. Every OIDC
            # provider has to support "login", unlike "select_account".
            params["prompt"] = "login"

        return f"{auth_endpoint}?{urlencode(params)}"

    async def _fetch_userinfo(self, metadata: dict, access_token: str) -> Optional[dict]:
        userinfo_endpoint = metadata.get("userinfo_endpoint")
        if not userinfo_endpoint or not access_token:
            return None
        try:
            ui_resp = await self._http.get(
                userinfo_endpoint,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if not ui_resp.is_success:
                logger.error(
                    "Userinfo endpoint HTTP %s: %s",
                    ui_resp.status_code,
                    ui_resp.text[:300],
                )
            ui_resp.raise_for_status()
            userinfo = ui_resp.json()
            logger.debug("Userinfo response keys: %s", list(userinfo.keys()))
            return userinfo if isinstance(userinfo, dict) else None
        except Exception as ue:
            logger.error("Userinfo endpoint call failed: %s", ue)
            return None

    async def authenticate(self, request: Any, **kwargs) -> AuthUser:
        """Exchange auth code for tokens and validate the ID token.

        Expected kwargs: code, code_verifier, nonce, redirect_uri
        """
        code = kwargs.get("code", "")
        code_verifier = kwargs.get("code_verifier", "")
        nonce = kwargs.get("nonce", "")
        redirect_uri = kwargs.get("redirect_uri", "")

        if not code:
            raise ValueError("Authorization code is required")

        metadata = await self._get_oidc_metadata()
        token_endpoint = metadata.get("token_endpoint")
        if not token_endpoint:
            raise ValueError("OIDC metadata missing token_endpoint")

        validate_endpoint_origin(token_endpoint, self._config.issuer_url)

        # Exchange code for tokens with PKCE verifier
        token_data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": self._config.client_id,
            "client_secret": self._config.get_secret_value(),
            "code_verifier": code_verifier,
        }

        try:
            resp = await self._http.post(token_endpoint, data=token_data)
            if not resp.is_success:
                logger.error(
                    "Token exchange HTTP %s for %s: %s",
                    resp.status_code,
                    token_endpoint,
                    resp.text[:500],
                )
            resp.raise_for_status()
            token_response = resp.json()
        except SSRFError:
            raise
        except Exception as e:
            logger.error("Token exchange failed: %s", type(e).__name__)
            raise ValueError("Token exchange failed")

        id_token_str = token_response.get("id_token")
        if not id_token_str:
            raise ValueError("Token response missing id_token")

        # Validate ID token with JWKS (retry once on key mismatch)
        jwks = await self._get_jwks()
        try:
            claims = self._validate_id_token(id_token_str, jwks, nonce)
        except ValueError:
            # Key rotation: refresh JWKS and retry once
            jwks = await self._get_jwks(force_refresh=True)
            claims = self._validate_id_token(id_token_str, jwks, nonce)

        email = claims.get("email")
        email_source = claims
        claim_path = kwargs.get("claim_path")
        needs_groups = claim_path is not None and _claim_missing(claims, claim_path)
        answered = False
        if not email or needs_groups:
            if not email:
                logger.warning(
                    "email claim missing from ID token for issuer %s; "
                    "falling back to userinfo endpoint. Available claims: %s",
                    self._config.issuer_url,
                    list(claims.keys()),
                )
            userinfo = await self._fetch_userinfo(metadata, token_response.get("access_token", ""))
            if userinfo and not email:
                email = userinfo.get("email")
                email_source = userinfo
            # OIDC Core 5.3.2: only an answer for the same subject may add claims (groups
            # can be set up to reach userinfo only). The ID token stays authoritative.
            answered = bool(
                userinfo and claims.get("sub") and userinfo.get("sub") == claims.get("sub")
            )
            if answered:
                claims = {**userinfo, **claims}
        # Only Rhesis sets this marker, never the IdP or a profile attribute.
        claims.pop(GROUPS_UNAVAILABLE, None)
        if needs_groups and not answered and _claim_missing(claims, claim_path):
            # Userinfo failed or answered for someone else: the groups are unknown, not empty.
            logger.warning("SSO groups unavailable for issuer %s", self._config.issuer_url)
            claims[GROUPS_UNAVAILABLE] = True

        if not email:
            raise SSOAuthError("email_missing", "Could not determine user email from IdP")
        if email_marked_unverified(email_source):
            raise SSOAuthError("email_unverified", "IdP reports the user email as unverified")

        logger.info(
            "SSO OIDC authentication successful: provider=%s, org_config_issuer=%s",
            "oidc",
            self._config.issuer_url,
        )

        return AuthUser(
            provider_type=AuthProviderType.OIDC,
            external_id=claims.get("sub", ""),
            email=email,
            name=claims.get("name"),
            given_name=claims.get("given_name"),
            family_name=claims.get("family_name"),
            picture=claims.get("picture"),
            raw_data={k: v for k, v in claims.items() if k not in ("at_hash", "c_hash")},
        )
