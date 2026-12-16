"""Tests for :mod:`rhesis.backend.ee.licensing.mint`.

Round-trip tests: mint_token -> verify_token -> assert entitlements match the
tier catalog. Also covers edge cases for private-key absence, blanket-subject
rejection, custom overrides, and the dry-run flag.

The ``patch_public_keys`` autouse fixture from conftest.py ensures
verification uses the throwaway test keypair rather than the baked-in keys.
The ``ed25519_keypair`` fixture from conftest.py provides the same throwaway
keypair; here we additionally expose the *private* key as
``RHESIS_LICENSE_PRIVATE_KEY`` so mint_token can sign with it.
"""

from __future__ import annotations

import base64
import uuid
from datetime import datetime, timezone
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)

from rhesis.backend.app.features import FeatureName
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.ee.licensing.entitlements import (
    BLANKET_SUBJECT,
    ENV_LICENSE_PRIVATE_KEY,
    LicenseEdition,
    LicenseStatus,
)
from rhesis.backend.ee.licensing.tiers import EDITION_ENTITLEMENTS, is_sellable
from rhesis.backend.ee.licensing.verify import verify_token

pytestmark = pytest.mark.skipif(
    not pytest.importorskip(
        "rhesis.backend.ee",
        reason="EE package not installed",
    ),
    reason="EE package not installed",
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def private_key_env(ed25519_keypair, monkeypatch):
    """Expose the throwaway private key as RHESIS_LICENSE_PRIVATE_KEY.

    Pairs with the session-scoped ``patch_public_keys`` autouse fixture from
    conftest.py so mint and verify use the same throwaway keypair.
    """
    private_key, _ = ed25519_keypair
    pem = private_key.private_bytes(
        encoding=Encoding.PEM,
        format=PrivateFormat.PKCS8,
        encryption_algorithm=NoEncryption(),
    ).decode()
    monkeypatch.setenv(ENV_LICENSE_PRIVATE_KEY, pem)


# ---------------------------------------------------------------------------
# mint_token -- round-trip tests per sellable edition
# ---------------------------------------------------------------------------


class TestMintTokenRoundTrip:
    """mint_token -> verify_token produces entitlements that match the catalog."""

    ORG_ID = "00000000-0000-0000-0000-000000000042"

    def _mint_and_verify(self, edition: LicenseEdition) -> Any:
        from rhesis.backend.ee.licensing.mint import mint_token

        token = mint_token(
            org_id=self.ORG_ID,
            edition=edition,
            kid="test-v1",
        )
        ent = verify_token(token)
        assert ent is not None, f"verify_token returned None for edition={edition}"
        return ent

    def test_team_round_trip(self, private_key_env):
        ent = self._mint_and_verify(LicenseEdition.TEAM)
        assert ent.edition is LicenseEdition.TEAM
        assert ent.status is LicenseStatus.ACTIVE
        assert ent.all_features is False
        assert ent.allows(FeatureName.RBAC.value) is True
        assert ent.allows(FeatureName.SSO.value) is False
        assert ent.sub == self.ORG_ID

    def test_enterprise_round_trip(self, private_key_env):
        ent = self._mint_and_verify(LicenseEdition.ENTERPRISE)
        assert ent.edition is LicenseEdition.ENTERPRISE
        assert ent.all_features is True
        assert ent.allows("any_future_feature") is True

    def test_master_round_trip(self, private_key_env):
        ent = self._mint_and_verify(LicenseEdition.MASTER)
        assert ent.edition is LicenseEdition.MASTER
        assert ent.all_features is True

    def test_all_sellable_editions_covered(self, private_key_env):
        """Ensure every sellable edition in the catalog has been exercised above."""
        covered = {
            LicenseEdition.TEAM,
            LicenseEdition.ENTERPRISE,
            LicenseEdition.MASTER,
        }
        sellable = {e for e in EDITION_ENTITLEMENTS if is_sellable(e)}
        assert covered == sellable


class TestMintTokenBlanket:
    def test_blanket_sub_verifies(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        token = mint_token(
            org_id=BLANKET_SUBJECT,
            edition=LicenseEdition.ENTERPRISE,
            kid="test-v1",
        )
        ent = verify_token(token)
        assert ent is not None
        assert ent.sub == BLANKET_SUBJECT
        assert ent.all_features is True


class TestMintTokenStandardClaims:
    """Standard JWT claims are stamped correctly."""

    ORG_ID = "00000000-0000-0000-0000-000000000099"

    def test_sub_is_org_id(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(mint_token(self.ORG_ID, LicenseEdition.ENTERPRISE, kid="test-v1"))
        assert ent is not None
        assert ent.sub == self.ORG_ID

    def test_jti_is_set_and_unique(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        ent1 = verify_token(mint_token(self.ORG_ID, LicenseEdition.ENTERPRISE, kid="test-v1"))
        ent2 = verify_token(mint_token(self.ORG_ID, LicenseEdition.ENTERPRISE, kid="test-v1"))
        assert ent1 is not None and ent2 is not None
        assert ent1.jti is not None
        assert ent2.jti is not None
        assert ent1.jti != ent2.jti

    def test_expiry_reflects_ttl_days(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(
            mint_token(
                self.ORG_ID,
                LicenseEdition.ENTERPRISE,
                ttl_days=30,
                kid="test-v1",
            )
        )
        assert ent is not None
        assert ent.expires_at is not None
        now = datetime.now(tz=timezone.utc)
        delta = ent.expires_at - now
        assert 29 * 86400 < delta.total_seconds() < 31 * 86400

    def test_status_is_passed_through(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(
            mint_token(
                self.ORG_ID,
                LicenseEdition.TEAM,
                status=LicenseStatus.PAST_DUE,
                kid="test-v1",
            )
        )
        assert ent is not None
        assert ent.status is LicenseStatus.PAST_DUE


class TestMintTokenPinnedClaims:
    """``jti``/``expires_at`` let rhesis-ee's registry reserve a grant's id and
    expiry before minting, so it records the grant without seeing the token."""

    ORG_ID = "00000000-0000-0000-0000-000000000099"
    JTI = "3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b"

    def test_given_jti_is_stamped(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(
            mint_token(self.ORG_ID, LicenseEdition.TEAM, kid="test-v1", jti=self.JTI)
        )
        assert ent is not None
        assert ent.jti == self.JTI

    def test_given_expiry_overrides_ttl_days(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        expires_at = datetime(2099, 1, 15, tzinfo=timezone.utc)
        ent = verify_token(
            mint_token(
                self.ORG_ID, LicenseEdition.TEAM, ttl_days=1, kid="test-v1", expires_at=expires_at
            )
        )
        assert ent is not None
        assert ent.expires_at == expires_at

    @pytest.mark.parametrize("jti", ["not-a-uuid", "", "1234"])
    def test_a_malformed_jti_is_refused(self, private_key_env, jti):
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(ValueError, match="jti"):
            mint_token(self.ORG_ID, LicenseEdition.TEAM, kid="test-v1", jti=jti)

    def test_a_uuid_object_is_accepted(self, private_key_env):
        """A registry holding the id as a ``uuid.UUID`` can pass it straight on."""
        import uuid

        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(
            mint_token(self.ORG_ID, LicenseEdition.TEAM, kid="test-v1", jti=uuid.UUID(self.JTI))
        )
        assert ent is not None
        assert ent.jti == self.JTI

    def test_the_nil_uuid_is_refused(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(ValueError, match="nil"):
            mint_token(
                self.ORG_ID,
                LicenseEdition.TEAM,
                kid="test-v1",
                jti="00000000-0000-0000-0000-000000000000",
            )

    def test_a_fractional_second_expiry_is_refused(self, private_key_env):
        """``exp`` is an integer: a fraction would be dropped silently, and the
        token would expire before the time the registry recorded."""
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(ValueError, match="whole seconds"):
            mint_token(
                self.ORG_ID,
                LicenseEdition.TEAM,
                kid="test-v1",
                expires_at=datetime(2099, 1, 1, 0, 0, 0, 500000, tzinfo=timezone.utc),
            )

    def test_a_naive_expiry_is_refused(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(ValueError, match="timezone-aware"):
            mint_token(
                self.ORG_ID, LicenseEdition.TEAM, kid="test-v1", expires_at=datetime(2099, 1, 1)
            )

    def test_a_past_expiry_is_refused(self, private_key_env):
        """An already-expired token would verify as unlicensed while the
        issuance run reports success."""
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(ValueError, match="future"):
            mint_token(
                self.ORG_ID,
                LicenseEdition.TEAM,
                kid="test-v1",
                expires_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
            )


# ---------------------------------------------------------------------------
# Custom overrides
# ---------------------------------------------------------------------------


class TestMintTokenOverrides:
    ORG_ID = "00000000-0000-0000-0000-000000000007"

    def test_custom_features_override_tier_defaults(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(
            mint_token(
                self.ORG_ID,
                LicenseEdition.TEAM,
                kid="test-v1",
                custom_features=["sso", "api_clients"],
            )
        )
        assert ent is not None
        assert ent.all_features is False
        assert ent.allows("sso") is True
        assert ent.allows("api_clients") is True

    def test_custom_limits_land_in_their_own_claim(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(
            mint_token(
                self.ORG_ID,
                LicenseEdition.TEAM,
                kid="test-v1",
                custom_limits={"seats": 200, "extra_quota": 50},
            )
        )
        assert ent is not None
        assert ent.custom_limits["seats"] == 200
        assert ent.custom_limits["extra_quota"] == 50

    def test_custom_limits_leave_the_tier_snapshot_alone(self, private_key_env):
        """The ``limits`` snapshot must keep reporting the tier, not the override.

        The two claims answer different questions -- "what did this tier look
        like when minted" vs "what was negotiated for this org" -- and only the
        second is enforced. Merging the override into the snapshot is what would
        make a bespoke cap indistinguishable from the tier's own number, and pin
        the org to its mint-time limits for every other resource.
        """
        from rhesis.backend.ee.licensing.mint import mint_token
        from rhesis.backend.ee.licensing.tiers import resolve_tier

        seats = str(QuotaResource.SEATS)
        tier_seats = resolve_tier(LicenseEdition.TEAM).limits[QuotaResource.SEATS]

        ent = verify_token(
            mint_token(
                self.ORG_ID,
                LicenseEdition.TEAM,
                kid="test-v1",
                custom_limits={seats: 99},
            )
        )
        assert ent is not None
        assert ent.custom_limits[seats] == 99
        assert ent.limits[seats] == tier_seats

    def test_no_custom_limits_means_an_empty_override_map(self, private_key_env):
        """Absent is the common case and must not read as "capped at nothing"."""
        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(mint_token(self.ORG_ID, LicenseEdition.ENTERPRISE, kid="test-v1"))
        assert ent is not None
        assert dict(ent.custom_limits) == {}

    def test_custom_retention_days_survives_a_mint_verify_round_trip(self, private_key_env):
        """End-to-end producer check. The read path (verify -> Entitlements ->
        provider.info -> ConfigQuotaProvider) is only reachable if minting can
        actually write this claim, which it could not before."""
        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(
            mint_token(
                self.ORG_ID,
                LicenseEdition.ENTERPRISE,
                kid="test-v1",
                custom_retention_days=180,
            )
        )
        assert ent is not None
        assert ent.custom_retention_days == 180

    def test_no_custom_retention_days_leaves_the_claim_absent(self, private_key_env):
        """Absent must stay absent so the resolver keeps the tier's own value
        instead of seeing an override it was never given."""
        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(mint_token(self.ORG_ID, LicenseEdition.ENTERPRISE, kid="test-v1"))
        assert ent is not None
        assert ent.custom_retention_days is None

    def test_custom_audit_log_retention_survives_a_mint_verify_round_trip(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        ent = verify_token(
            mint_token(
                self.ORG_ID,
                LicenseEdition.ENTERPRISE,
                kid="test-v1",
                custom_audit_log_retention_days=1095,
            )
        )
        assert ent is not None
        assert (ent.custom_audit_log_retention_days, ent.custom_retention_days) == (1095, None)

    @pytest.mark.parametrize("bad", [89, 0, True, 400.5])
    def test_an_audit_log_override_under_90_days_is_refused_at_mint_time(
        self, private_key_env, bad
    ):
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(ValueError, match="custom_audit_log_retention_days"):
            mint_token(
                self.ORG_ID,
                LicenseEdition.ENTERPRISE,
                kid="test-v1",
                custom_audit_log_retention_days=bad,
            )

    @pytest.mark.parametrize("bad", [0, -30, True, False])
    def test_a_non_positive_retention_override_is_refused_at_mint_time(self, private_key_env, bad):
        """Caught when the token is issued rather than silently ignored at
        resolution time, so a bad deal never ships as a signed licence."""
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(ValueError, match="custom_retention_days"):
            mint_token(
                self.ORG_ID,
                LicenseEdition.ENTERPRISE,
                kid="test-v1",
                custom_retention_days=bad,
            )


# ---------------------------------------------------------------------------
# Error cases
# ---------------------------------------------------------------------------


class TestMintTokenErrors:
    ORG_ID = "00000000-0000-0000-0000-000000000001"

    def test_missing_private_key_raises(self, monkeypatch):
        monkeypatch.delenv(ENV_LICENSE_PRIVATE_KEY, raising=False)
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(RuntimeError, match=ENV_LICENSE_PRIVATE_KEY):
            mint_token(self.ORG_ID, LicenseEdition.ENTERPRISE, kid="test-v1")

    def test_empty_private_key_raises(self, monkeypatch):
        monkeypatch.setenv(ENV_LICENSE_PRIVATE_KEY, "   ")
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(RuntimeError, match=ENV_LICENSE_PRIVATE_KEY):
            mint_token(self.ORG_ID, LicenseEdition.ENTERPRISE, kid="test-v1")

    def test_invalid_pem_raises(self, monkeypatch):
        monkeypatch.setenv(ENV_LICENSE_PRIVATE_KEY, "not-a-pem")
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(RuntimeError):
            mint_token(self.ORG_ID, LicenseEdition.ENTERPRISE, kid="test-v1")

    def test_base64_encoded_pem_is_accepted(self, ed25519_keypair, monkeypatch):
        """A base64-encoded PEM is accepted identically to a raw PEM."""
        from cryptography.hazmat.primitives.serialization import (
            Encoding,
            NoEncryption,
            PrivateFormat,
        )

        private_key, _ = ed25519_keypair
        pem = private_key.private_bytes(
            encoding=Encoding.PEM,
            format=PrivateFormat.PKCS8,
            encryption_algorithm=NoEncryption(),
        ).decode()
        b64_pem = base64.b64encode(pem.encode()).decode()
        monkeypatch.setenv(ENV_LICENSE_PRIVATE_KEY, b64_pem)

        from rhesis.backend.ee.licensing.mint import mint_token

        token = mint_token(self.ORG_ID, LicenseEdition.ENTERPRISE, kid="test-v1")
        ent = verify_token(token)
        assert ent is not None
        assert ent.edition == LicenseEdition.ENTERPRISE

    def test_invalid_base64_content_raises(self, monkeypatch):
        """A non-PEM string that is valid base64 but decodes to garbage."""
        junk_b64 = base64.b64encode(b"this is not a pem").decode()
        monkeypatch.setenv(ENV_LICENSE_PRIVATE_KEY, junk_b64)
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(RuntimeError):
            mint_token(self.ORG_ID, LicenseEdition.ENTERPRISE, kid="test-v1")

    def test_unknown_edition_raises(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(KeyError):
            mint_token(self.ORG_ID, LicenseEdition.UNKNOWN, kid="test-v1")

    def test_community_edition_raises(self, private_key_env):
        """COMMUNITY has a catalog entry (for limits lookups) but must
        never be minted -- self-hosted/unlicensed orgs get free-tier
        defaults without a signed token, not a "community" license."""
        from rhesis.backend.ee.licensing.mint import mint_token

        with pytest.raises(KeyError):
            mint_token(self.ORG_ID, LicenseEdition.COMMUNITY, kid="test-v1")


# ---------------------------------------------------------------------------
# issue() -- DB write path
# ---------------------------------------------------------------------------


class TestIssue:
    ORG_ID = "00000000-0000-0000-0000-000000000011"

    def _make_db(self):
        """Return a mock Session with a fake Organization row."""
        org = MagicMock()
        org.id = self.ORG_ID
        org.license = None

        db = MagicMock()
        db.query.return_value.filter.return_value.one.return_value = org
        return db, org

    def test_pinned_claims_reach_the_token(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import issue

        db, _ = self._make_db()
        expires_at = datetime(2099, 1, 15, tzinfo=timezone.utc)
        token = issue(
            db,
            org_id=self.ORG_ID,
            edition=LicenseEdition.TEAM,
            kid="test-v1",
            dry_run=True,
            jti="3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b",
            expires_at=expires_at,
        )
        ent = verify_token(token)
        assert ent is not None
        assert ent.jti == "3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b"
        assert ent.expires_at == expires_at

    def test_dry_run_returns_token_without_writing(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import issue

        db, org = self._make_db()
        token = issue(
            db,
            org_id=self.ORG_ID,
            edition=LicenseEdition.ENTERPRISE,
            kid="test-v1",
            dry_run=True,
        )
        assert token
        ent = verify_token(token)
        assert ent is not None
        assert ent.sub == self.ORG_ID
        db.commit.assert_not_called()
        assert org.license is None

    def test_live_issue_writes_and_commits(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import issue

        db, org = self._make_db()

        with patch("rhesis.backend.app.database.bind_scope_to_session") as mock_bind:
            token = issue(
                db,
                org_id=self.ORG_ID,
                edition=LicenseEdition.ENTERPRISE,
                kid="test-v1",
                dry_run=False,
            )

        mock_bind.assert_called_once_with(db, organization_id=self.ORG_ID)
        assert org.license == token
        db.commit.assert_called_once()

    def test_live_issue_is_idempotent(self, private_key_env):
        """Calling issue twice overwrites the token."""
        from rhesis.backend.ee.licensing.mint import issue

        db, org = self._make_db()
        with patch("rhesis.backend.app.database.bind_scope_to_session"):
            token1 = issue(
                db,
                org_id=self.ORG_ID,
                edition=LicenseEdition.ENTERPRISE,
                kid="test-v1",
            )
        with patch("rhesis.backend.app.database.bind_scope_to_session"):
            token2 = issue(
                db,
                org_id=self.ORG_ID,
                edition=LicenseEdition.ENTERPRISE,
                kid="test-v1",
            )
        ent1 = verify_token(token1)
        ent2 = verify_token(token2)
        assert ent1 is not None and ent2 is not None
        assert ent1.jti != ent2.jti

    def test_blanket_subject_rejected(self, private_key_env):
        from rhesis.backend.ee.licensing.mint import issue

        db, _ = self._make_db()
        with pytest.raises(ValueError, match=r"\*"):
            issue(db, org_id=BLANKET_SUBJECT, edition=LicenseEdition.ENTERPRISE)

    def test_returned_token_verifies(self, private_key_env):
        """The token returned by issue() passes verify_token."""
        from rhesis.backend.ee.licensing.mint import issue

        db, _ = self._make_db()
        with patch("rhesis.backend.app.database.bind_scope_to_session"):
            token = issue(
                db,
                org_id=self.ORG_ID,
                edition=LicenseEdition.TEAM,
                kid="test-v1",
            )
        ent = verify_token(token)
        assert ent is not None
        assert ent.edition is LicenseEdition.TEAM
        assert ent.sub == self.ORG_ID

    def test_live_issue_drops_cached_permission_answers(self, private_key_env):
        """A new licence is honoured at once, not after the permission cache expires."""
        from rhesis.backend.app.services.permission_cache import get_permission_cache
        from rhesis.backend.ee.licensing.mint import issue

        org_id = uuid.UUID(self.ORG_ID)
        user_id, other_org = uuid.uuid4(), uuid.uuid4()
        cache = get_permission_cache()
        cache.set_rbac_active(org_id, False)
        cache.set(user_id, org_id, None, "test_set:create", True, scope_fingerprint="read")
        cache.set_rbac_active(other_org, False)

        db, _ = self._make_db()
        with patch("rhesis.backend.app.database.bind_scope_to_session"):
            issue(db, org_id=self.ORG_ID, edition=LicenseEdition.ENTERPRISE, kid="test-v1")

        assert cache.get_rbac_active(org_id) is None
        assert cache.get(user_id, org_id, None, "test_set:create", "read") is None
        assert cache.get_rbac_active(other_org) is False


class TestDeliverToSecretManager:
    """deliver_to_secret_manager -- self-hosted delivery, no DB involved."""

    def test_writes_token_as_new_version_and_returns_version_name(self):
        from rhesis.backend.ee.licensing.mint import deliver_to_secret_manager

        client = MagicMock()
        client.add_secret_version.return_value.name = (
            "projects/my-proj/secrets/my-secret/versions/7"
        )
        with patch(
            "google.cloud.secretmanager.SecretManagerServiceClient",
            return_value=client,
        ):
            result = deliver_to_secret_manager(
                "the-token-value",
                project_id="my-proj",
                secret_name="my-secret",
            )

        assert result == "projects/my-proj/secrets/my-secret/versions/7"
        client.add_secret_version.assert_called_once_with(
            request={
                "parent": "projects/my-proj/secrets/my-secret",
                "payload": {"data": b"the-token-value"},
            }
        )

    def test_api_error_raises_runtime_error_without_leaking_token(self):
        from google.api_core.exceptions import PermissionDenied

        from rhesis.backend.ee.licensing.mint import deliver_to_secret_manager

        client = MagicMock()
        client.add_secret_version.side_effect = PermissionDenied("denied")
        with patch(
            "google.cloud.secretmanager.SecretManagerServiceClient",
            return_value=client,
        ):
            with pytest.raises(RuntimeError) as exc_info:
                deliver_to_secret_manager(
                    "super-secret-token",
                    project_id="my-proj",
                    secret_name="missing-secret",
                )

        assert "super-secret-token" not in str(exc_info.value)
        assert "missing-secret" in str(exc_info.value)
