"""
Unit tests for password hashing utilities.

Tests the hash_password() and verify_password() functions in encryption.py.
"""

import pytest
from faker import Faker

fake = Faker()


class TestPasswordHashing:
    """Tests for password hashing functions."""

    @pytest.mark.unit
    def test_hash_password_returns_string(self):
        """Test that hash_password returns a string."""
        from rhesis.backend.app.utils.encryption import hash_password

        password = fake.password(length=12)
        hashed = hash_password(password)

        assert isinstance(hashed, str)
        assert len(hashed) > 0

    @pytest.mark.unit
    def test_hash_password_different_each_time(self):
        """Test that same password produces different hashes (salt)."""
        from rhesis.backend.app.utils.encryption import hash_password

        password = fake.password(length=12)
        hash1 = hash_password(password)
        hash2 = hash_password(password)

        # Hashes should be different due to unique salts
        assert hash1 != hash2

    @pytest.mark.unit
    def test_hash_password_argon2id_format(self):
        """Test that hash is Argon2id with OWASP's minimum cost."""
        from rhesis.backend.app.utils.encryption import hash_password

        password = fake.password(length=12)
        hashed = hash_password(password)

        assert hashed.startswith("$argon2id$v=19$m=19456,t=2,p=1$")

    @pytest.mark.unit
    def test_hash_password_empty_raises_error(self):
        """Test that empty password raises ValueError."""
        from rhesis.backend.app.utils.encryption import hash_password

        with pytest.raises(ValueError, match="Password cannot be empty"):
            hash_password("")

    @pytest.mark.unit
    def test_hash_password_none_raises_error(self):
        """Test that None password raises ValueError."""
        from rhesis.backend.app.utils.encryption import hash_password

        with pytest.raises(ValueError, match="Password cannot be empty"):
            hash_password(None)


class TestPasswordVerification:
    """Tests for password verification functions."""

    @pytest.mark.unit
    def test_verify_password_correct(self):
        """Test that correct password verifies successfully."""
        from rhesis.backend.app.utils.encryption import hash_password, verify_password

        password = fake.password(length=12)
        hashed = hash_password(password)

        assert verify_password(password, hashed) is True

    @pytest.mark.unit
    def test_verify_password_incorrect(self):
        """Test that incorrect password fails verification."""
        from rhesis.backend.app.utils.encryption import hash_password, verify_password

        password = fake.password(length=12)
        wrong_password = fake.password(length=12)
        hashed = hash_password(password)

        assert verify_password(wrong_password, hashed) is False

    @pytest.mark.unit
    def test_verify_password_empty_plain_returns_false(self):
        """Test that empty plain password returns False."""
        from rhesis.backend.app.utils.encryption import hash_password, verify_password

        password = fake.password(length=12)
        hashed = hash_password(password)

        assert verify_password("", hashed) is False

    @pytest.mark.unit
    def test_verify_password_empty_hash_returns_false(self):
        """Test that empty hash returns False."""
        from rhesis.backend.app.utils.encryption import verify_password

        password = fake.password(length=12)

        assert verify_password(password, "") is False

    @pytest.mark.unit
    def test_verify_password_none_plain_returns_false(self):
        """Test that None plain password returns False."""
        from rhesis.backend.app.utils.encryption import hash_password, verify_password

        password = fake.password(length=12)
        hashed = hash_password(password)

        assert verify_password(None, hashed) is False

    @pytest.mark.unit
    def test_verify_password_none_hash_returns_false(self):
        """Test that None hash returns False."""
        from rhesis.backend.app.utils.encryption import verify_password

        password = fake.password(length=12)

        assert verify_password(password, None) is False

    @pytest.mark.unit
    def test_verify_password_invalid_hash_returns_false(self):
        """Test that invalid hash format returns False."""
        from rhesis.backend.app.utils.encryption import verify_password

        password = fake.password(length=12)

        # Various invalid hash formats
        invalid_hashes = [
            "not_a_hash",
            "12345",
            "$2b$invalid",
            "a" * 60,  # Wrong format but right length
        ]

        for invalid_hash in invalid_hashes:
            assert verify_password(password, invalid_hash) is False


class TestPasswordSecurityProperties:
    """Tests for security properties of password hashing."""

    @pytest.mark.unit
    def test_hash_is_not_reversible(self):
        """Test that hash doesn't contain the original password."""
        from rhesis.backend.app.utils.encryption import hash_password

        password = "MySecretPassword123!"
        hashed = hash_password(password)

        # Hash should not contain the password
        assert password not in hashed

    @pytest.mark.unit
    def test_different_passwords_different_hashes(self):
        """Test that different passwords produce different hashes."""
        from rhesis.backend.app.utils.encryption import hash_password

        password1 = fake.password(length=12)
        password2 = fake.password(length=12)

        hash1 = hash_password(password1)
        hash2 = hash_password(password2)

        assert hash1 != hash2

    @pytest.mark.unit
    def test_hash_length_is_consistent(self):
        """Test that hash length is consistent regardless of password length."""
        from rhesis.backend.app.utils.encryption import hash_password

        short_password = "short"
        long_password = fake.password(length=100)

        short_hash = hash_password(short_password)
        long_hash = hash_password(long_password)

        assert len(short_hash) == len(long_hash)

    @pytest.mark.unit
    def test_unicode_password_support(self):
        """Test that unicode passwords are supported."""
        from rhesis.backend.app.utils.encryption import hash_password, verify_password

        unicode_password = "密码Password123!🔐"
        hashed = hash_password(unicode_password)

        assert verify_password(unicode_password, hashed) is True

    @pytest.mark.unit
    def test_very_long_password(self):
        """Test that very long passwords work correctly."""
        from rhesis.backend.app.utils.encryption import hash_password, verify_password

        long_password = fake.password(length=200)
        hashed = hash_password(long_password)

        assert verify_password(long_password, hashed) is True
        # Every character counts, including those past 72 bytes.
        assert verify_password(long_password[:-1], hashed) is False


class TestHashingConcurrency:
    @pytest.mark.unit
    def test_at_most_four_hashes_run_at_once(self, monkeypatch):
        """Each hash holds 19 MiB, so simultaneous logins must queue."""
        import threading
        import time
        from concurrent.futures import ThreadPoolExecutor

        from rhesis.backend.app.utils import encryption

        lock, running, peak = threading.Lock(), 0, 0

        class SlowContext:
            def verify(self, *_):
                nonlocal running, peak
                with lock:
                    running += 1
                    peak = max(peak, running)
                time.sleep(0.02)
                with lock:
                    running -= 1
                return True

        monkeypatch.setattr(encryption, "_pwd_context", SlowContext())
        with ThreadPoolExecutor(12) as pool:
            assert all(pool.map(lambda _: encryption.verify_password("pw", "hash"), range(12)))
        assert peak == 4


class TestStoredBcryptHashes:
    """Hashes stored before Argon2id still verify and are marked for replacement."""

    @pytest.mark.unit
    @pytest.mark.parametrize("password", ["Password123!", "密码Password123!🔐", "long" * 30])
    def test_bcrypt_hash_verifies_and_needs_rehash(self, password):
        from passlib.hash import bcrypt

        from rhesis.backend.app.utils.encryption import (
            hash_password,
            password_needs_rehash,
            verify_password,
        )

        stored = bcrypt.using(rounds=4).hash(password)

        assert verify_password(password, stored) is True
        assert verify_password("wrong", stored) is False
        assert password_needs_rehash(stored) is True
        assert password_needs_rehash(hash_password(password)) is False
