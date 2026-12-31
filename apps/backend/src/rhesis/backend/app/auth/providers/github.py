"""
GitHub OAuth Authentication Provider.

This provider handles authentication via GitHub's OAuth 2.0.
"""

import logging
from typing import Any, Optional

from authlib.integrations.starlette_client import OAuth
from fastapi import HTTPException, Request, status

from rhesis.backend.app.auth.constants import AuthProviderType
from rhesis.backend.app.auth.providers.base import AuthProvider, AuthUser
from rhesis.backend.app.config.settings import get_auth_settings

logger = logging.getLogger(__name__)


class GitHubProvider(AuthProvider):
    """
    GitHub OAuth authentication provider.

    Implements GitHub Sign-In using OAuth 2.0.

    Environment variables:
        GH_CLIENT_ID: GitHub OAuth client ID (required to enable)
        GH_CLIENT_SECRET: GitHub OAuth client secret (required to enable)

    Setup:
        1. Go to https://github.com/settings/developers
        2. Click "New OAuth App" or "Register a new application"
        3. Fill in the application details:
           - Application name: Your app name
           - Homepage URL: Your app URL
           - Authorization callback URL: https://yourapp.com/api/backend/auth/callback
             (FRONTEND_URL + /api/backend/auth/callback)
        4. Copy the client ID and generate a client secret
        5. Set GH_CLIENT_ID and GH_CLIENT_SECRET environment variables

    Note:
        GitHub may not return an email if the user has set their email to private.
        In this case, we fetch the primary email from the emails endpoint.
    """

    def __init__(self):
        """Initialize the GitHub OAuth client."""
        self._oauth: Optional[OAuth] = None

    @property
    def name(self) -> str:
        """Return the provider name."""
        return "github"

    @property
    def display_name(self) -> str:
        """Return the display name for UI."""
        return "GitHub"

    @property
    def is_enabled(self) -> bool:
        """
        Check if GitHub OAuth is configured.

        Both GH_CLIENT_ID and GH_CLIENT_SECRET must be set.
        """
        return get_auth_settings().github_enabled

    @property
    def is_oauth(self) -> bool:
        """GitHub uses OAuth flow."""
        return True

    def _get_oauth(self) -> OAuth:
        """
        Get or create the OAuth client instance.

        Uses lazy initialization to avoid errors when credentials aren't set.
        """
        if self._oauth is None:
            settings = get_auth_settings()
            self._oauth = OAuth()
            self._oauth.register(
                name="github",
                client_id=settings.github_client_id,
                client_secret=settings.github_client_secret,
                access_token_url="https://github.com/login/oauth/access_token",
                authorize_url="https://github.com/login/oauth/authorize",
                api_base_url="https://api.github.com/",
                client_kwargs={
                    "scope": "user:email read:user",
                },
            )
        return self._oauth

    async def get_authorization_url(self, request: Request, redirect_uri: str) -> Any:
        """
        Get the GitHub authorization URL.

        Args:
            request: The FastAPI request object
            redirect_uri: The callback URL after authorization

        Returns:
            RedirectResponse to GitHub's authorization page
        """
        if not self.is_enabled:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="GitHub authentication is not configured",
            )

        oauth = self._get_oauth()
        return await oauth.github.authorize_redirect(
            request,
            redirect_uri,
            prompt="select_account",  # Always show account selector
        )

    async def _get_verified_email(
        self, oauth: OAuth, token: dict, profile_email: Optional[str]
    ) -> Optional[str]:
        """
        Pick a verified email from GitHub's emails endpoint.

        Accounts are matched by email, so only an address GitHub has verified may
        log in. The public profile email is kept when it is verified; otherwise the
        primary verified email, then any verified one.

        Args:
            oauth: The OAuth client instance
            token: The access token
            profile_email: The email on the public profile, if any

        Returns:
            A verified email, or None if the account has none
        """
        try:
            resp = await oauth.github.get("user/emails", token=token)
            emails = resp.json()
        except Exception as e:
            logger.warning(f"Failed to fetch GitHub emails: {e}")
            return None

        verified = [e.get("email") for e in emails if e.get("verified") and e.get("email")]
        if profile_email and profile_email.lower() in {e.lower() for e in verified}:
            return profile_email
        for email_data in emails:
            if email_data.get("primary") and email_data.get("verified"):
                return email_data.get("email")
        return verified[0] if verified else None

    async def authenticate(self, request: Request, **kwargs) -> AuthUser:
        """
        Authenticate user after GitHub OAuth callback.

        Args:
            request: The FastAPI request object containing OAuth callback data
            **kwargs: Additional arguments (ignored)

        Returns:
            AuthUser with the authenticated user's information

        Raises:
            HTTPException: If authentication fails
        """
        if not self.is_enabled:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="GitHub authentication is not configured",
            )

        try:
            oauth = self._get_oauth()
            token = await oauth.github.authorize_access_token(request)

            # Get user info from GitHub API
            resp = await oauth.github.get("user", token=token)
            userinfo = resp.json()

            if not userinfo:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Failed to get user information from GitHub",
                )

            email = await self._get_verified_email(oauth, token, userinfo.get("email"))

            if not email:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "Could not retrieve email from GitHub. "
                        "Please make sure you have a verified email on your GitHub account."
                    ),
                )

            # Parse name
            name = userinfo.get("name") or userinfo.get("login")
            given_name = None
            family_name = None

            if name and " " in name:
                parts = name.split(" ", 1)
                given_name = parts[0]
                family_name = parts[1] if len(parts) > 1 else None

            logger.info(f"Successful GitHub OAuth login for: {email}")

            return AuthUser(
                provider_type=AuthProviderType.GITHUB,
                external_id=str(userinfo.get("id")),
                email=email,
                name=name,
                given_name=given_name,
                family_name=family_name,
                picture=userinfo.get("avatar_url"),
                raw_data=userinfo,
            )

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"GitHub OAuth error: {str(e)}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"GitHub authentication failed: {str(e)}",
            )
