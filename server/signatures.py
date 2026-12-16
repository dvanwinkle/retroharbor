"""Verify device request signatures (decision 028).

Each device holds an Ed25519 key. A request carries
`Authorization: Signature <device> <unix time> <nonce> <signature>` over the
method, request target, time, nonce and body hash. The server stores public
keys only, and a nonce is accepted once.
"""

import hashlib
import re
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError

PATTERN = re.compile(
    r"Signature ([0-9a-f]{32}) ([0-9]{1,12}) ([0-9a-f]{32}) ([0-9a-f]{128})"
)
VERIFIED = "retroharbor.device_id"
# Handhelds without a battery clock drift. They correct from X-Server-Time.
WINDOW = 600
# Largest device body: a 16 MiB save plus headroom.
BODY_LIMIT = 17 << 20


class Rejected(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def message(method: str, target: str, stamp: str, nonce: str, body: bytes) -> bytes:
    digest = hashlib.sha256(body).hexdigest()
    return "\n".join([method, target, stamp, nonce, digest]).encode()


def verify(db: Engine, header: str, method: str, target: str, body: bytes) -> str:
    """Return the device ID for a valid, fresh, unused signature."""
    match = PATTERN.fullmatch(header)
    if not match:
        raise Rejected("Device credentials required")
    device, stamp, nonce, signature = match.groups()
    if abs(time.time() - int(stamp)) > WINDOW:
        raise Rejected("Clock skew")
    with db.begin() as c:
        c.exec_driver_sql("begin immediate")
        row = c.exec_driver_sql(
            "select key,state from devices where id=?", (device,)
        ).first()
        if not row or not row.key or row.state == "revoked":
            raise Rejected("Device unavailable")
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(row.key)).verify(
                bytes.fromhex(signature), message(method, target, stamp, nonce, body)
            )
        except InvalidSignature:
            raise Rejected("Invalid signature") from None
        c.exec_driver_sql("delete from nonces where expires<unixepoch()")
        try:
            c.exec_driver_sql(
                "insert into nonces values(?,?,unixepoch()+?)",
                (device, nonce, 2 * WINDOW),
            )
        except IntegrityError:
            raise Rejected("Replayed request") from None
    return device
