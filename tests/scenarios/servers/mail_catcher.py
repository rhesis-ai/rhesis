"""Local mail catcher for the release scenarios: SMTP on MAIL_PORT, the caught mail as JSON on
MAIL_PORT + 1.

./rh scenarios points the backend's SMTP_* settings here, so no scenario mails anyone. The
backend always uses STARTTLS and AUTH, so this accepts both, with a throwaway certificate.

    GET /messages?to=<address>   the mail sent to that address, oldest first
"""

import datetime
import email
import email.policy
import html as htmllib
import json
import os
import re
import ssl
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

PORT = int(os.environ["MAIL_PORT"])
messages: list[dict] = []


def tls_context() -> ssl.SSLContext:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    folder = Path(tempfile.mkdtemp())
    (folder / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (folder / "key.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(folder / "cert.pem", folder / "key.pem")
    return ctx


def body(msg, kind: str) -> str:
    part = msg.get_body((kind,))
    return part.get_content() if part else ""


class Handler:
    async def handle_DATA(self, server, session, envelope):
        msg = email.message_from_bytes(envelope.content, policy=email.policy.default)
        text, html = body(msg, "plain"), htmllib.unescape(body(msg, "html"))
        messages.append(
            {
                "to": [r.lower() for r in envelope.rcpt_tos],
                "subject": str(msg["Subject"] or ""),
                "text": text or re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)),
                "links": sorted(set(re.findall(r'https?://[^\s"\'<>]+', text + html))),
            }
        )
        return "250 OK"


class Api(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/health":
            body = {"ok": True}
        elif url.path == "/messages":
            to = parse_qs(url.query).get("to", [""])[0].lower()
            body = [m for m in messages if not to or to in m["to"]]
        else:
            self.send_error(404)
            return
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    controller = Controller(
        Handler(),
        hostname="127.0.0.1",
        port=PORT,
        tls_context=tls_context(),
        authenticator=lambda *args: AuthResult(success=True),
        auth_require_tls=True,
    )
    controller.start()
    print(f"mail catcher: smtp {PORT}, api {PORT + 1}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT + 1), Api).serve_forever()
