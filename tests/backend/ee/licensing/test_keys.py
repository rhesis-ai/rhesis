"""Which license signing keys an install trusts."""

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from rhesis.backend.ee.licensing.entitlements import ENV_LICENSE_PUBLIC_KEY, LicenseEdition
from rhesis.backend.ee.licensing.keys import get_public_keys
from rhesis.backend.ee.licensing.mint import mint_token
from rhesis.backend.ee.licensing.verify import _parse_token, verify_token

REPO_ROOT = Path(__file__).resolve().parents[4]
NONPROD_KID = "rhesis-nonprod-v1"
NONPROD_PEM = REPO_ROOT / "ee/backend/license-keys" / f"{NONPROD_KID}.pem"


@pytest.fixture(autouse=True)
def _real_keys(patch_public_keys, monkeypatch):
    """Undo the shared fixture's key patch: these tests are about the real key loading."""
    monkeypatch.delenv(ENV_LICENSE_PUBLIC_KEY, raising=False)
    get_public_keys.cache_clear()
    _parse_token.cache_clear()
    # Not monkeypatch: it can be undone after the shared patch, which puts that patch's mock back.
    with patch("rhesis.backend.ee.licensing.verify.get_public_keys", get_public_keys):
        yield
    get_public_keys.cache_clear()
    _parse_token.cache_clear()


def _pem(key) -> str:
    return key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()


def test_a_default_install_trusts_only_the_production_key():
    assert set(get_public_keys()) == {"rhesis-prod-v1"}


def test_the_nonproduction_key_is_trusted_when_added(monkeypatch):
    monkeypatch.setenv(ENV_LICENSE_PUBLIC_KEY, NONPROD_PEM.read_text())

    keys = get_public_keys()
    assert "rhesis-prod-v1" in keys
    assert NONPROD_PEM.read_text().strip() in [_pem(key).strip() for key in keys.values()]


def test_a_license_from_another_key_works_only_where_that_key_is_added(monkeypatch):
    signer = Ed25519PrivateKey.generate()
    monkeypatch.setattr("rhesis.backend.ee.licensing.mint._load_private_key", lambda: signer)
    token = mint_token("*", LicenseEdition.ENTERPRISE, kid=NONPROD_KID)

    assert verify_token(token) is None

    monkeypatch.setenv(ENV_LICENSE_PUBLIC_KEY, _pem(signer.public_key()))
    get_public_keys.cache_clear()
    _parse_token.cache_clear()
    entitlements = verify_token(token)
    assert entitlements is not None
    assert entitlements.edition is LicenseEdition.ENTERPRISE


@pytest.mark.parametrize("env", ["dev", "stg"])
def test_our_dev_and_staging_values_add_the_nonproduction_key(env):
    values = yaml.safe_load((REPO_ROOT / f"charts/rhesis/values-{env}.yaml").read_text())
    assert values["config"]["licensePublicKey"].strip() == NONPROD_PEM.read_text().strip()
