import hashlib
import random
import secrets
import socket
import time

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def free_port():
    """Below the range systems use for outgoing connections, so nothing else
    takes the port between this check and its use."""
    while True:
        port = random.randrange(20000, 30000)
        try:
            with socket.create_server(("", port)):
                return port
        except OSError:
            continue


class Signer(httpx.Auth):
    """Sign requests the way the Go agent does (decision 028)."""

    requires_request_body = True

    def __init__(self) -> None:
        self.private = Ed25519PrivateKey.generate()
        self.device = ""
        self.offset = 0

    @property
    def public(self) -> str:
        return self.private.public_key().public_bytes_raw().hex()

    def header(self, method, target, body, stamp=None, nonce=None):
        stamp = stamp or str(int(time.time()) + self.offset)
        nonce = nonce or secrets.token_hex(16)
        digest = hashlib.sha256(body).hexdigest()
        message = "\n".join([method, target, stamp, nonce, digest]).encode()
        signature = self.private.sign(message).hex()
        return f"Signature {self.device} {stamp} {nonce} {signature}"

    def auth_flow(self, request):
        request.headers["Authorization"] = self.header(
            request.method, request.url.raw_path.decode(), request.content
        )
        yield request


@pytest.fixture
def signer():
    return Signer
