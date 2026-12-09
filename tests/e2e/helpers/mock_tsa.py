"""A minimal RFC 3161 Time-Stamping Authority for tests (Wave 5.5 #17).

It answers ``POST`` ``application/timestamp-query`` with a real ``TimeStampResp``: a
CMS SignedData over TSTInfo, signed with RSA/SHA-256 by a self-signed certificate
(extended key usage ``timeStamping``) that it embeds, echoing the request's message
imprint and nonce. ``openssl ts -verify`` accepts its tokens with that certificate as
the CA. Used by the ledger unit tests (``build_response``) and the billing e2e
(``serve``), with the API's ``LEDGER_TSA_URL`` pointed at it.
"""

from __future__ import annotations

import hashlib
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def _len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _tlv(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _len(len(content)) + content


def _int(value: int) -> bytes:
    return _tlv(0x02, value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big", signed=True))


def _oid(oid: str) -> bytes:
    parts = [int(p) for p in oid.split(".")]
    body = bytearray([40 * parts[0] + parts[1]])
    for part in parts[2:]:
        chunk = [part & 0x7F]
        part >>= 7
        while part:
            chunk.append(0x80 | (part & 0x7F))
            part >>= 7
        body.extend(reversed(chunk))
    return _tlv(0x06, bytes(body))


def _seq(*items: bytes) -> bytes:
    return _tlv(0x30, b"".join(items))


def _set(*items: bytes) -> bytes:
    return _tlv(0x31, b"".join(sorted(items)))


def _parse(data: bytes, pos: int = 0) -> tuple[int, bytes, bytes, int]:
    tag, length, head = data[pos], data[pos + 1], 2
    if length & 0x80:
        count = length & 0x7F
        length = int.from_bytes(data[pos + 2 : pos + 2 + count], "big")
        head += count
    end = pos + head + length
    return tag, data[pos + head : end], data[pos:end], end


def _children(content: bytes) -> list[tuple[int, bytes, bytes]]:
    out, pos = [], 0
    while pos < len(content):
        tag, body, raw, pos = _parse(content, pos)
        out.append((tag, body, raw))
    return out


class MockTSA:
    """A TSA key and certificate, and the responses it signs."""

    POLICY = "1.2.3.4.1"

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "RunLedger test TSA")])
        now = datetime.now(UTC)
        self.cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=365))
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.TIME_STAMPING]), critical=True
            )
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(self.key, hashes.SHA256())
        )
        self.serial = 0
        self.requests: list[bytes] = []

    @property
    def cert_sha256(self) -> str:
        return self.cert.fingerprint(hashes.SHA256()).hex()

    def build_response(self, request: bytes, *, imprint_digest: bytes | None = None) -> bytes:
        """A granted TimeStampResp for a TimeStampReq (``imprint_digest`` overrides the
        digest it attests, to make a token for the wrong data)."""
        self.requests.append(request)
        _, req_body, _, _ = _parse(request)
        fields = _children(req_body)
        imprint_raw = fields[1][2]
        if imprint_digest is not None:
            alg = _children(fields[1][1])[0][2]
            imprint_raw = _seq(alg, _tlv(0x04, imprint_digest))
        nonce = next((raw for tag, _, raw in fields[2:] if tag == 0x02), b"")
        self.serial += 1
        gen_time = datetime.now(UTC).strftime("%Y%m%d%H%M%SZ").encode()
        tst = _seq(
            _int(1), _oid(self.POLICY), imprint_raw, _int(self.serial), _tlv(0x18, gen_time), nonce
        )
        from cryptography.hazmat.primitives.serialization import Encoding  # noqa: PLC0415

        cert_hash = hashlib.sha256(self.cert.public_bytes(Encoding.DER)).digest()
        attrs = [
            _seq(_oid("1.2.840.113549.1.9.3"), _set(_oid("1.2.840.113549.1.9.16.1.4"))),
            _seq(_oid("1.2.840.113549.1.9.4"), _set(_tlv(0x04, hashlib.sha256(tst).digest()))),
            # ESS signingCertificateV2 (RFC 5816): binds the signing certificate.
            _seq(
                _oid("1.2.840.113549.1.9.16.2.47"),
                _set(_seq(_seq(_seq(_tlv(0x04, cert_hash))))),
            ),
        ]
        attrs_content = b"".join(sorted(attrs))
        signature = self.key.sign(_tlv(0x31, attrs_content), padding.PKCS1v15(), hashes.SHA256())
        sha256_alg = _seq(_oid("2.16.840.1.101.3.4.2.1"), b"\x05\x00")
        signer = _seq(
            _int(1),
            _seq(self.cert.issuer.public_bytes(), _int(self.cert.serial_number)),
            sha256_alg,
            _tlv(0xA0, attrs_content),
            _seq(_oid("1.2.840.113549.1.1.1"), b"\x05\x00"),
            _tlv(0x04, signature),
        )
        signed_data = _seq(
            _int(3),
            _set(sha256_alg),
            _seq(_oid("1.2.840.113549.1.9.16.1.4"), _tlv(0xA0, _tlv(0x04, tst))),
            _tlv(0xA0, self.cert.public_bytes(Encoding.DER)),
            _set(signer),
        )
        token = _seq(_oid("1.2.840.113549.1.7.2"), _tlv(0xA0, signed_data))
        return _seq(_seq(_int(0)), token)


def serve(port: int, host: str = "0.0.0.0") -> tuple[MockTSA, ThreadingHTTPServer]:  # noqa: S104
    """Run a mock TSA on ``host:port`` in a daemon thread."""
    tsa = MockTSA()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            try:
                answer = tsa.build_response(body)
            except Exception:  # noqa: BLE001
                self.send_response(400)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("content-type", "application/timestamp-reply")
            self.send_header("content-length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return tsa, server
