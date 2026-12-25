"""
Email/Password Authentication Provider.

This provider handles traditional email/password authentication,
including user registration and login.
"""

import logging
from typing import Optional

import anyio
from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.constants import AuthProviderType
from rhesis.backend.app.auth.password_policy import validate_password
from rhesis.backend.app.auth.providers.base import AuthProvider, AuthUser
from rhesis.backend.app.config.settings import get_auth_settings
from rhesis.backend.app.models.user import User
from rhesis.backend.app.utils.encryption import (
    hash_password,
    password_needs_rehash,
    verify_password,
)
from rhesis.backend.app.utils.redact import redact_email

logger = logging.getLogger(__name__)


def _upgrade_password_hash(db: Session, user: User, password: str) -> None:
    """Re-hash a just-verified password stored with bcrypt or older parameters.

    Best-effort: a failure keeps the old hash and never blocks the login.
    """
    from rhesis.backend.app.crud.user import replace_password_hash

    # bcrypt ignores bytes past 72, so at that length the real password may be longer.
    if len(password.encode()) >= 72 or not password_needs_rehash(user.password_hash):
        return
    try:
        with db.begin_nested():
            replace_password_hash(db, user.id, user.password_hash, hash_password(password))
    except Exception as e:
        # Only the type: a database error's text includes the hashes.
        logger.warning("Could not upgrade a password hash: %s", type(e).__name__)


class EmailProvider(AuthProvider):
    """
    Email/password authentication provider.

    This is the default authentication method that allows users to
    register and log in with an email address and password.

    Environment variables:
        AUTH_EMAIL_PASSWORD_ENABLED: Set to 'true' to enable (default: true)
        AUTH_REGISTRATION_ENABLED: Set to 'true' to allow new registrations (default: true)

    Features:
        - User registration with email/password
        - Login with email/password
        - Password hashing with Argon2id (older bcrypt hashes are upgraded at login)
        - Configurable registration (can be disabled for invite-only)
    """

    @property
    def name(self) -> str:
        """Return the provider name."""
        return "email"

    @property
    def display_name(self) -> str:
        """Return the display name for UI."""
        return "Email"

    @property
    def is_enabled(self) -> bool:
        """
        Check if email/password authentication is enabled.

        Returns True by default unless explicitly disabled.
        """
        return get_auth_settings().email_password_enabled

    @property
    def is_oauth(self) -> bool:
        """Email provider is not OAuth-based."""
        return False

    @property
    def is_registration_enabled(self) -> bool:
        """
        Check if new user registration is enabled.

        Can be disabled for invite-only deployments.
        """
        return get_auth_settings().registration_enabled

    async def authenticate(
        self,
        request: Request,
        email: Optional[str] = None,
        password: Optional[str] = None,
        db: Optional[Session] = None,
        **kwargs,
    ) -> AuthUser:
        """
        Authenticate a user with email and password.

        Args:
            request: The FastAPI request object
            email: The user's email address
            password: The user's password
            db: Database session for user lookup
            **kwargs: Additional arguments (ignored)

        Returns:
            AuthUser with the authenticated user's information

        Raises:
            HTTPException: If credentials are invalid or missing
        """
        return await anyio.to_thread.run_sync(self.authenticate_sync, email, password, db)

    def authenticate_sync(
        self,
        email: Optional[str],
        password: Optional[str],
        db: Optional[Session],
    ) -> AuthUser:
        """Blocking body of :meth:`authenticate`; must run in a worker thread.

        Both the user lookup (psycopg) and the password hash compare block, so this
        never runs on the event loop. Callers that are already in a thread --
        ``/auth/login/email`` -- call this directly rather than paying a second
        thread hop.
        """
        if not email or not password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email and password are required",
            )

        if not db:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database session required for email authentication",
            )

        # Import here to avoid circular imports
        from rhesis.backend.app.crud import user as user_crud

        # Look up user by email
        user = user_crud.get_user_by_email(db, email)

        if not user:
            logger.warning(
                "Login attempt for non-existent email: %s",
                redact_email(email),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        # Check if user has a password set
        if not user.password_hash:
            logger.warning(
                "Login attempt for user without password: %s",
                redact_email(email),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "message": ("Please use a magic link or reset your password."),
                    "error_code": "password_not_set",
                },
            )

        # Verify password
        if not verify_password(password, user.password_hash):
            logger.warning("Invalid password attempt for: %s", redact_email(email))
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        _upgrade_password_hash(db, user, password)

        logger.info("Successful email/password login for: %s", redact_email(email))

        return AuthUser(
            provider_type=AuthProviderType.EMAIL,
            external_id=str(user.id),
            email=user.email,
            name=user.name,
            given_name=user.given_name,
            family_name=user.family_name,
            picture=user.picture,
            raw_data={"user_id": str(user.id)},
        )

    async def register(
        self,
        request: Request,
        email: str,
        password: str,
        name: Optional[str] = None,
        db: Optional[Session] = None,
        **kwargs,
    ) -> AuthUser:
        """
        Register a new user with email and password.

        Args:
            request: The FastAPI request object
            email: The user's email address
            password: The user's password
            name: Optional display name
            db: Database session for user creation
            **kwargs: Additional arguments (ignored)

        Returns:
            AuthUser with the new user's information

        Raises:
            HTTPException: If registration is disabled or email exists
        """
        if not self.is_registration_enabled:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User registration is disabled",
            )

        if not email or not password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email and password are required",
            )

        await validate_password(
            password,
            context={"email": email, "name": name or ""},
        )

        if not db:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database session required for registration",
            )

        return await anyio.to_thread.run_sync(self.register_sync, email, password, name, db)

    def register_sync(
        self,
        email: str,
        password: str,
        name: Optional[str],
        db: Session,
    ) -> AuthUser:
        """Blocking tail of :meth:`register`; must run in a worker thread.

        Everything here blocks: the MX lookup is DNS I/O, the uniqueness check
        is a query, hashing burns a core, and the insert is another query. The
        password policy check is *not* here -- it stays awaited in
        :meth:`register` so a weak password is still rejected before we spend a
        DNS round trip or a password hash on it.
        """
        # Import here to avoid circular imports
        from rhesis.backend.app.auth.disposable_email import screen_signup_email
        from rhesis.backend.app.auth.email_verification import verification_deadline
        from rhesis.backend.app.crud import user as user_crud
        from rhesis.backend.app.schemas import UserCreate
        from rhesis.backend.app.utils.validation import validate_and_normalize_email

        # Validate, normalize, and verify the email domain can receive mail.
        try:
            normalized_email = validate_and_normalize_email(email, True)
            screen_signup_email(normalized_email, source="password_register")
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(e),
            )

        # Check if user already exists
        existing_user = user_crud.get_user_by_email(db, normalized_email)
        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An account with this email already exists",
            )

        # Hash password
        password_hash = hash_password(password)

        # Create user
        user_data = UserCreate(
            email=normalized_email,
            name=name,
            password_hash=password_hash,
            provider_type=AuthProviderType.EMAIL,
            is_active=True,
        )

        user = user_crud.create_user(db, user_data)
        user.email_verification_due_at = verification_deadline()
        db.flush()
        logger.info(
            "New user registered via email: %s",
            redact_email(normalized_email),
        )

        return AuthUser(
            provider_type=AuthProviderType.EMAIL,
            external_id=str(user.id),
            email=user.email,
            name=user.name,
            given_name=user.given_name,
            family_name=user.family_name,
            picture=user.picture,
            raw_data={"user_id": str(user.id)},
        )

    def get_provider_info(self):
        """Get provider information including registration status."""
        info = super().get_provider_info()
        info["registration_enabled"] = self.is_registration_enabled
        return info
