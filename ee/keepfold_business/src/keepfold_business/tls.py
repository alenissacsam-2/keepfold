"""TLS for the team server: a generated CA and server certificate (with the configured names and
addresses as SANs), or the firm's own PEM files; and the TLS 1.3-only context uvicorn serves with.

Generated files live in `<root>/server/tls/`: ca.pem (what members pin; its SHA-256 fingerprint is
what `init` and the join page show), ca.key, server.pem (+ chain), server.key. The CA key never
leaves the folder. A server certificate is made again when the configured names change or it has
under 30 days left; the CA lasts 10 years."""

from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import os
import ssl
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from keepfold import atomic
from keepfold_business.config import ConfigError, TeamConfig

CA_YEARS, SERVER_DAYS, RENEW_DAYS = 10, 825, 30


class Material(NamedTuple):
    """The files the server is served with: the certificate chain, its key, and the CA members
    pin (None with the firm's own files)."""

    cert: Path  # the server certificate (chain)
    key: Path
    ca: Path | None  # the CA members pin; None with the firm's own files


def folder(root: Path) -> Path:
    """The folder of the generated TLS files in a team root."""
    return Path(root) / "server" / "tls"


def _write(path: Path, data: bytes, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(path, data)
    if private:
        os.chmod(path, 0o600)  # owner-only where the OS honours it


def _pem_cert(c: x509.Certificate) -> bytes:
    return c.public_bytes(serialization.Encoding.PEM)


def _pem_key(k) -> bytes:
    return k.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def _san(hosts: Iterable[str]) -> list[x509.GeneralName]:
    out: list[x509.GeneralName] = []
    for h in hosts:
        try:
            out.append(x509.IPAddress(ipaddress.ip_address(h)))
        except ValueError:
            out.append(x509.DNSName(h))
    return out


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _make_ca() -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "Keepfold team CA"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Keepfold Business"),
        ]
    )
    now = _now()
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=365 * CA_YEARS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                crl_sign=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return cert, key


def _make_server(ca: x509.Certificate, ca_key, hosts: tuple[str, ...]):
    key = ec.generate_private_key(ec.SECP256R1())
    now = _now()
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hosts[0])]))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=SERVER_DAYS))
        .add_extension(x509.SubjectAlternativeName(_san(hosts)), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_encipherment=False,
                content_commitment=False,
                data_encipherment=False,
                key_agreement=True,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    return cert, key


def names(cert: x509.Certificate) -> set[str]:
    """The DNS names and IP addresses in a certificate's SAN."""
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return set()
    return set(san.get_values_for_type(x509.DNSName)) | {
        str(i) for i in san.get_values_for_type(x509.IPAddress)
    }


def load_cert(path: Path) -> x509.Certificate:
    """A PEM certificate file, parsed."""
    return x509.load_pem_x509_certificate(Path(path).read_bytes())


def fingerprint(ca_pem: Path | bytes) -> str:
    """The SHA-256 of a certificate's DER, as `AB:CD:...` (what a member compares on joining)."""
    data = ca_pem if isinstance(ca_pem, bytes) else Path(ca_pem).read_bytes()
    der = x509.load_pem_x509_certificate(data).public_bytes(serialization.Encoding.DER)
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i : i + 2] for i in range(0, len(h), 2))


def ensure(root: Path, cfg: TeamConfig) -> Material:
    """The certificate material to serve with: the firm's PEM files (checked to exist), or the
    generated CA and server certificate (made, or made again when stale)."""
    if cfg.tls == "files":
        cert, key = Path(cfg.tls_cert), Path(cfg.tls_key)
        for p in (cert, key):
            if not p.is_file():
                raise ConfigError(f"team.yaml: the TLS file {p.name} was not found")
        return Material(cert, key, None)
    d = folder(root)
    ca_pem, ca_key_pem = d / "ca.pem", d / "ca.key"
    if ca_pem.is_file() and ca_key_pem.is_file():
        ca = load_cert(ca_pem)
        ca_key = serialization.load_pem_private_key(ca_key_pem.read_bytes(), None)
    else:
        ca, ca_key = _make_ca()
        _write(ca_pem, _pem_cert(ca))
        _write(ca_key_pem, _pem_key(ca_key), private=True)
    srv_pem, srv_key = d / "server.pem", d / "server.key"
    if srv_pem.is_file() and srv_key.is_file():
        cur = load_cert(srv_pem)
        fresh = cur.not_valid_after_utc - _now() > dt.timedelta(days=RENEW_DAYS)
        if fresh and names(cur) == set(cfg.hosts) and cur.issuer == ca.subject:
            return Material(srv_pem, srv_key, ca_pem)
    cert, key = _make_server(ca, ca_key, cfg.hosts)
    _write(srv_pem, _pem_cert(cert) + _pem_cert(ca))
    _write(srv_key, _pem_key(key), private=True)
    return Material(srv_pem, srv_key, ca_pem)


def ssl_context_factory(config, default_factory) -> ssl.SSLContext:
    """uvicorn's `ssl_context_factory`: its own context (certificate, ALPN) with TLS 1.3 as the
    minimum, so a TLS 1.2 client is refused at the handshake."""
    ctx = default_factory()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    return ctx
