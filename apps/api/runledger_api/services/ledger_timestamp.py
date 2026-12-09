"""External anchoring of sealed ledger snapshots: RFC 3161 trusted timestamps
(Wave 5.5 #17).

The bucket anchor (``services.ledger_anchor``) copies a sealed snapshot off the
database, but whoever runs the bucket can still rewrite it unless Object Lock is on. A
trusted timestamp is anchored outside the deployment altogether: a Time-Stamping
Authority (``LEDGER_TSA_URL``, e.g. ``https://freetsa.org/tsr`` or
``http://timestamp.digicert.com``) signs "this digest existed at this time" with its own
key. Nobody who controls the database, the app secret or the bucket can make a token for
a different digest or an earlier time.

The digest is SHA-256 over the snapshot's canonical anchor payload (the same JSON the
bucket anchor stores: hash, chain link, manifest root, count). The token is stored with
the snapshot and checked on every verify:

- the token's message imprint equals the digest of the snapshot as it is now;
- its signature verifies with the TSA certificate it carries (``certReq``), over signed
  attributes whose message digest matches the timestamp info;
- with ``LEDGER_TSA_CERT_SHA256`` set, the signing certificate is that one (pinning).

Chaining the TSA certificate to a root is left to the auditor, who can check the
exported token offline: ``openssl ts -verify -data payload.json -in token.tsr
-CAfile tsa-ca.pem`` (``GET /ledger/snapshots/{date}/timestamp``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.serialization import Encoding

_DER = Encoding.DER

log = structlog.get_logger()

# ── Minimal DER ────────────────────────────────────────────────────────────────

OID_SHA256 = "2.16.840.1.101.3.4.2.1"
OID_SIGNED_DATA = "1.2.840.113549.1.7.2"
OID_TST_INFO = "1.2.840.113549.1.9.16.1.4"
OID_MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
OID_SIGNING_CERT_V2 = "1.2.840.113549.1.9.16.2.47"
OID_SIGNING_CERT = "1.2.840.113549.1.9.16.2.12"
_HASHES: dict[str, type[hashes.HashAlgorithm]] = {
    "1.3.14.3.2.26": hashes.SHA1,
    "2.16.840.1.101.3.4.2.1": hashes.SHA256,
    "2.16.840.1.101.3.4.2.2": hashes.SHA384,
    "2.16.840.1.101.3.4.2.3": hashes.SHA512,
}


class TimestampError(Exception):
    """A timestamp couldn't be obtained or doesn't verify (message is safe to show)."""


def _len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def tlv(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _len(len(content)) + content


def der_int(value: int) -> bytes:
    raw = value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big", signed=True)
    return tlv(0x02, raw)


def der_oid(oid: str) -> bytes:
    parts = [int(p) for p in oid.split(".")]
    body = bytearray([40 * parts[0] + parts[1]])
    for part in parts[2:]:
        chunk = [part & 0x7F]
        part >>= 7
        while part:
            chunk.append(0x80 | (part & 0x7F))
            part >>= 7
        body.extend(reversed(chunk))
    return tlv(0x06, bytes(body))


def seq(*items: bytes) -> bytes:
    return tlv(0x30, b"".join(items))


@dataclass
class Node:
    tag: int
    content: bytes
    raw: bytes  # the whole TLV

    def children(self) -> list[Node]:
        return parse_all(self.content)


def parse_one(data: bytes, pos: int = 0) -> tuple[Node, int]:
    if pos + 2 > len(data):
        raise TimestampError("truncated DER")
    tag = data[pos]
    length = data[pos + 1]
    head = 2
    if length & 0x80:
        count = length & 0x7F
        if count == 0 or count > 4:
            raise TimestampError("unsupported DER length")
        length = int.from_bytes(data[pos + 2 : pos + 2 + count], "big")
        head += count
    end = pos + head + length
    if end > len(data):
        raise TimestampError("truncated DER")
    return Node(tag, data[pos + head : end], data[pos:end]), end


def parse_all(data: bytes) -> list[Node]:
    out, pos = [], 0
    while pos < len(data):
        node, pos = parse_one(data, pos)
        out.append(node)
    return out


def oid_str(node: Node) -> str:
    raw = node.content
    parts = [raw[0] // 40, raw[0] % 40]
    value = 0
    for byte in raw[1:]:
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            parts.append(value)
            value = 0
    return ".".join(str(p) for p in parts)


def int_val(node: Node) -> int:
    return int.from_bytes(node.content, "big", signed=True)


# ── Request and token ──────────────────────────────────────────────────────────


def snapshot_digest(payload: dict[str, Any]) -> bytes:
    """SHA-256 of the canonical anchor payload (sorted keys, as the bucket anchor)."""
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).digest()


def build_request(digest: bytes, nonce: int) -> bytes:
    """TimeStampReq: v1, SHA-256 message imprint, a nonce, certReq TRUE."""
    imprint = seq(seq(der_oid(OID_SHA256), b"\x05\x00"), tlv(0x04, digest))
    return seq(der_int(1), imprint, der_int(nonce), tlv(0x01, b"\xff"))


@dataclass
class TokenInfo:
    gen_time: datetime
    serial: int
    policy: str
    nonce: int | None
    signer_subject: str
    signer_sha256: str


def _token_from_response(resp: bytes) -> bytes:
    """The TimeStampToken (ContentInfo) of a granted TimeStampResp."""
    top, _ = parse_one(resp)
    parts = top.children()
    if not parts:
        raise TimestampError("empty timestamp response")
    status = int_val(parts[0].children()[0])
    if status not in (0, 1):  # granted, grantedWithMods
        raise TimestampError(f"the TSA refused the request (status {status})")
    if len(parts) < 2:
        raise TimestampError("the TSA granted the request but sent no token")
    return parts[1].raw


def verify_token(
    token: bytes, digest: bytes, *, nonce: int | None = None, pin_sha256: str | None = None
) -> TokenInfo:
    """Check a TimeStampToken against ``digest``; returns what it attests."""
    content_info = parse_one(token)[0].children()
    if oid_str(content_info[0]) != OID_SIGNED_DATA:
        raise TimestampError("the token is not CMS SignedData")
    signed_data = content_info[1].children()[0].children()
    encap = signed_data[2].children()
    if oid_str(encap[0]) != OID_TST_INFO:
        raise TimestampError("the token does not carry TSTInfo")
    tst_der = encap[1].children()[0].content  # [0] EXPLICIT OCTET STRING
    certs: list[x509.Certificate] = []
    signer_infos: list[Node] = []
    for node in signed_data[3:]:
        if node.tag == 0xA0:  # [0] IMPLICIT certificates
            certs = [x509.load_der_x509_certificate(c.raw) for c in node.children()]
        elif node.tag == 0x31:
            signer_infos = node.children()
    if not signer_infos:
        raise TimestampError("the token has no signer")
    if not certs:
        raise TimestampError("the token carries no TSA certificate (certReq was not honoured)")

    tst = parse_one(tst_der)[0].children()
    imprint = tst[2].children()
    if imprint[1].content != digest:
        raise TimestampError("the timestamp is for a different digest than this snapshot")
    gen_time_raw = tst[4].content.decode()
    gen_time = _parse_generalized_time(gen_time_raw)
    token_nonce = next((int_val(n) for n in tst[5:] if n.tag == 0x02), None)
    if nonce is not None and token_nonce != nonce:
        raise TimestampError("the timestamp's nonce does not match the request")

    signer = signer_infos[0].children()
    digest_alg = oid_str(signer[2].children()[0])
    hash_cls = _HASHES.get(digest_alg)
    if hash_cls is None:
        raise TimestampError(f"unsupported digest algorithm {digest_alg}")
    signed_attrs = next((n for n in signer if n.tag == 0xA0), None)
    if signed_attrs is None:
        raise TimestampError("the signer has no signed attributes")
    message_digest = None
    cert_ids: list[tuple[str, bytes]] = []  # (hash algorithm, certificate hash)
    for attr in signed_attrs.children():
        kids = attr.children()
        attr_oid = oid_str(kids[0])
        if attr_oid == OID_MESSAGE_DIGEST:
            message_digest = kids[1].children()[0].content
        elif attr_oid in (OID_SIGNING_CERT_V2, OID_SIGNING_CERT):
            cert_ids += _ess_cert_ids(kids[1].children()[0], v2=attr_oid == OID_SIGNING_CERT_V2)
    tst_hash = hashes.Hash(hash_cls())
    tst_hash.update(tst_der)
    if message_digest != tst_hash.finalize():
        raise TimestampError("the signed attributes don't match the timestamp info")
    signature = next(n for n in reversed(signer) if n.tag == 0x04).content
    to_verify = tlv(0x31, signed_attrs.content)  # signed as a SET OF, not [0]
    signer_cert = _verifying_cert(certs, signature, to_verify, hash_cls)
    if cert_ids:
        # ESS signing-certificate attribute: the signed attributes name the certificate.
        cert_der = signer_cert.public_bytes(_DER)
        named = False
        for alg, cert_hash in cert_ids:
            h = hashes.Hash(_HASHES.get(alg, hashes.SHA256)())
            h.update(cert_der)
            named = named or h.finalize() == cert_hash
        if not named:
            raise TimestampError("the signing-certificate attribute names another certificate")
    fingerprint = signer_cert.fingerprint(hashes.SHA256()).hex()
    if pin_sha256 and fingerprint.lower() != pin_sha256.replace(":", "").lower():
        raise TimestampError("the token is signed by a TSA certificate other than the pinned one")
    return TokenInfo(
        gen_time=gen_time,
        serial=int_val(tst[3]),
        policy=oid_str(tst[1]),
        nonce=token_nonce,
        signer_subject=signer_cert.subject.rfc4514_string(),
        signer_sha256=fingerprint,
    )


def _ess_cert_ids(signing_cert: Node, *, v2: bool) -> list[tuple[str, bytes]]:
    """(hash algorithm, hash) of each ESSCertID(v2) in a SigningCertificate(V2)."""
    out: list[tuple[str, bytes]] = []
    for cert_id in signing_cert.children()[0].children():
        parts = cert_id.children()
        if v2 and parts and parts[0].tag == 0x30:  # explicit hashAlgorithm
            out.append((oid_str(parts[0].children()[0]), parts[1].content))
        elif parts:
            out.append((OID_SHA256 if v2 else "1.3.14.3.2.26", parts[0].content))
    return out


def _verifying_cert(
    certs: list[x509.Certificate],
    signature: bytes,
    data: bytes,
    hash_cls: type[hashes.HashAlgorithm],
) -> x509.Certificate:
    for cert in certs:
        key = cert.public_key()
        try:
            if isinstance(key, rsa.RSAPublicKey):
                key.verify(signature, data, padding.PKCS1v15(), hash_cls())
            elif isinstance(key, ec.EllipticCurvePublicKey):
                key.verify(signature, data, ec.ECDSA(hash_cls()))
            else:
                continue
            return cert
        except InvalidSignature:
            continue
    raise TimestampError("the token's signature does not verify with its TSA certificate")


def _parse_generalized_time(raw: str) -> datetime:
    text = raw.rstrip("Z")
    main, _, frac = text.partition(".")
    parsed = datetime.strptime(main, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    if frac:
        parsed = parsed.replace(microsecond=int(frac[:6].ljust(6, "0")))
    return parsed


async def request_timestamp(
    url: str, digest: bytes, *, timeout_s: float = 10.0, pin_sha256: str | None = None
) -> tuple[bytes, TokenInfo]:
    """Ask the TSA at ``url`` to timestamp ``digest``; returns (token DER, what it says)."""
    nonce = secrets.randbits(63)
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(
                url,
                content=build_request(digest, nonce),
                headers={"Content-Type": "application/timestamp-query"},
            )
    except httpx.HTTPError as exc:
        raise TimestampError(f"TSA unreachable: {type(exc).__name__}") from exc
    if resp.status_code != 200:
        raise TimestampError(f"TSA answered HTTP {resp.status_code}")
    token = _token_from_response(resp.content)
    return token, verify_token(token, digest, nonce=nonce, pin_sha256=pin_sha256)


def encode_token(token: bytes) -> str:
    return base64.b64encode(token).decode()


def decode_token(text: str) -> bytes:
    return base64.b64decode(text)
