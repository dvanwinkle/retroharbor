"""The server's own TLS identity for handhelds on the LAN (decision 028).

Devices pin the SHA-256 of the certificate's public key, the same format as
an operator-supplied proxy pin, so no certificate authority or DNS is needed.
"""

import datetime
import hashlib
import os
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def fingerprint(cert_pem: bytes) -> str:
    spki = (
        x509.load_pem_x509_certificate(cert_pem)
        .public_key()
        .public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    return hashlib.sha256(spki).hexdigest()


def write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def ensure(data: Path) -> tuple[Path, Path]:
    """Return the key and certificate paths, creating them once on first start."""
    folder = data / "identity"
    key_path, cert_path = folder / "key.pem", folder / "cert.pem"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_mode & 0o077:
        raise RuntimeError("The identity directory must be private to the server")
    if key_path.exists():
        key = serialization.load_pem_private_key(key_path.read_bytes(), None)
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            raise RuntimeError("Unexpected server identity key type")
    elif cert_path.exists():
        # Devices pin this key. Replacing it would orphan every paired device.
        raise RuntimeError("Server identity key missing. Restore it from a backup.")
    else:
        key = ec.generate_private_key(ec.SECP256R1())
        write_private(
            key_path,
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
        )
    if cert_path.exists():
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        if cert.public_key() != key.public_key():
            raise RuntimeError("Server identity certificate does not match its key")
        return key_path, cert_path
    # Pins cover the public key only, so a lost certificate can be rebuilt.
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "RetroHarbor")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        # RFC 5280 value for a certificate with no well-defined expiry.
        .not_valid_after(
            datetime.datetime(9999, 12, 31, 23, 59, 59, tzinfo=datetime.UTC)
        )
        .sign(key, hashes.SHA256())
    )
    write_private(cert_path, cert.public_bytes(serialization.Encoding.PEM))
    return key_path, cert_path
