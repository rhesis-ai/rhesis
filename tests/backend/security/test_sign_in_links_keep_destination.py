"""Every way to sign in brings people back to where they were going.

An app's sign-in request (``rhesis login``) lives in the query of that destination, so it
has to arrive exactly as it was sent, or the app waits forever.
"""

from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import status

CONSENT = (
    "/oauth/authorize?client_id=cli&scope=tests+runs"
    "&redirect_uri=http%3A%2F%2F127.0.0.1%3A4000%2Fcallback%3Fa%3D1%26b%3D2&state=x%2By"
)
EMAIL = "sign-in-links@local.dev"


@pytest.fixture
def mailer():
    with patch("rhesis.backend.app.routers.auth._get_email_service") as service:
        service.return_value = Mock()
        yield service.return_value


def _link(send: Mock, name: str) -> dict:
    send.assert_called_once()
    link = urlsplit(send.call_args.kwargs[name])
    return {key: value[0] for key, value in parse_qs(link.query).items()}


def _ask_for_a_magic_link(client, return_to):
    response = client.post("/auth/magic-link", json={"email": EMAIL, "return_to": return_to})
    assert response.status_code == status.HTTP_200_OK, response.text


class TestEmailedLinks:
    def test_a_magic_link_carries_the_destination(self, client, mailer):
        _ask_for_a_magic_link(client, CONSENT)

        query = _link(mailer.send_magic_link_email, "magic_link_url")
        assert query["return_to"] == CONSENT
        assert query["token"]

    def test_a_verification_link_carries_it_too(self, client, mailer):
        body = {"email": EMAIL, "return_to": CONSENT}
        registered = client.post(
            "/auth/register", json={**body, "password": "a long enough passphrase 42"}
        )
        assert registered.status_code == status.HTTP_200_OK, registered.text
        send = mailer.send_verification_email
        assert _link(send, "verification_url")["return_to"] == CONSENT

        send.reset_mock()
        assert client.post("/auth/resend-verification", json=body).status_code == 200
        assert _link(send, "verification_url")["return_to"] == CONSENT

    def test_a_password_reset_link_carries_it_too(self, client, mailer):
        _ask_for_a_magic_link(client, None)  # makes the account

        body = {"email": EMAIL, "return_to": CONSENT}
        assert client.post("/auth/forgot-password", json=body).status_code == 200
        query = _link(mailer.send_password_reset_email, "reset_url")
        assert query["return_to"] == CONSENT

    @pytest.mark.parametrize(
        "return_to",
        [None, "", "//evil.example", "https://evil.example", "/\\evil.example", "/.//evil.example"],
    )
    def test_nothing_else_gets_into_the_email(self, client, mailer, return_to):
        _ask_for_a_magic_link(client, return_to)
        assert set(_link(mailer.send_magic_link_email, "magic_link_url")) == {"token"}

    def test_a_very_long_destination_is_left_out(self, client, mailer):
        _ask_for_a_magic_link(client, "/tests?q=" + "a" * 3000)
        assert set(_link(mailer.send_magic_link_email, "magic_link_url")) == {"token"}


def test_sso_returns_the_destination_as_it_was_sent():
    from rhesis.backend.ee.sso.router import _validate_return_to

    assert _validate_return_to(CONSENT) == CONSENT
