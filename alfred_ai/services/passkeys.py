"""Passkey (WebAuthn) checks for ALFRED Link phones (LINK2-002), on the cryptography package ALFRED already ships.

Only what ALFRED asks for is accepted: a user-verified passkey (fingerprint, face or screen lock) on the phone, ES256 or
RS256, attestation "none" (no vendor certificate is checked or kept), bound to ALFRED Link's own https address.
"""
from __future__ import annotations

import base64
import hashlib
import json
import struct

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

UP, UV, AT = 0x01, 0x04, 0x40
ES256, RS256 = -7, -257


class PasskeyError(ValueError):
    """Shown to the person as is."""


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text) -> bytes:
    if not isinstance(text, str) or len(text) > 65536:
        raise PasskeyError("The passkey reply was not readable.")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError):
        raise PasskeyError("The passkey reply was not readable.") from None


def cbor(data: bytes, at: int = 0, depth: int = 0):
    """(value, next offset) for the definite-length CBOR that WebAuthn uses; anything else is refused."""
    if depth > 8 or at >= len(data):
        raise PasskeyError("The passkey reply was not readable.")
    major, info, at = data[at] >> 5, data[at] & 31, at + 1
    if info < 24:
        length = info
    elif info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        if at + size > len(data):
            raise PasskeyError("The passkey reply was not readable.")
        length, at = int.from_bytes(data[at:at + size], "big"), at + size
    else:
        raise PasskeyError("The passkey reply was not readable.")
    if major == 0:
        return length, at
    if major == 1:
        return -1 - length, at
    if major in (2, 3):
        if at + length > len(data):
            raise PasskeyError("The passkey reply was not readable.")
        raw = data[at:at + length]
        try:
            return (raw if major == 2 else raw.decode("utf-8")), at + length
        except UnicodeDecodeError:
            raise PasskeyError("The passkey reply was not readable.") from None
    if major == 4:
        items = []
        for _ in range(min(length, 256)):
            item, at = cbor(data, at, depth + 1)
            items.append(item)
        return items, at
    if major == 5:
        found = {}
        for _ in range(min(length, 256)):
            key, at = cbor(data, at, depth + 1)
            if isinstance(key, (list, dict)):
                raise PasskeyError("The passkey reply was not readable.")
            found[key], at = cbor(data, at, depth + 1)
        return found, at
    if major == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], at
    raise PasskeyError("The passkey reply was not readable.")


def _client_data(raw: bytes, kind: str, challenge: bytes, origin: str) -> None:
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, dict) or data.get("type") != kind or data.get("origin") != origin or data.get("crossOrigin") is True:
        raise PasskeyError("This passkey was made for another address. Open ALFRED from its ALFRED Link address.")
    if data.get("challenge") != b64(challenge):
        raise PasskeyError("This passkey request expired. Start again.")


def _auth_data(raw: bytes, rp_id: str, *, created: bool) -> tuple[int, int]:
    if len(raw) < 37 or raw[:32] != hashlib.sha256(rp_id.encode()).digest():
        raise PasskeyError("This passkey belongs to another address.")
    flags, count = raw[32], struct.unpack(">I", raw[33:37])[0]
    if not flags & UP or not flags & UV:
        raise PasskeyError("Unlock the phone with its fingerprint, face or screen lock to use the passkey.")
    if created and not flags & AT:
        raise PasskeyError("The phone did not create a passkey.")
    return flags, count


def public_key(cose: dict):
    """A cryptography public key from a COSE key (EC2 P-256 with ES256, or RSA with RS256)."""
    if cose.get(1) == 2 and cose.get(3) == ES256 and cose.get(-1) == 1 and all(isinstance(cose.get(k), bytes) and len(cose[k]) == 32 for k in (-2, -3)):
        return ec.EllipticCurvePublicNumbers(int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-3], "big"), ec.SECP256R1()).public_key()
    if cose.get(1) == 3 and cose.get(3) == RS256 and isinstance(cose.get(-1), bytes) and isinstance(cose.get(-2), bytes) and len(cose[-1]) >= 256:
        return rsa.RSAPublicNumbers(int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-1], "big")).public_key()
    raise PasskeyError("This phone's passkey type is not supported.")


def register(*, client_data_json: str, attestation_object: str, challenge: bytes, rp_id: str, origin: str) -> dict:
    """Check a new passkey; returns its id, public key (DER, base64url) and signature counter."""
    client_raw = unb64(client_data_json)
    _client_data(client_raw, "webauthn.create", challenge, origin)
    attestation, _ = cbor(unb64(attestation_object))
    raw = attestation.get("authData") if isinstance(attestation, dict) else None
    if not isinstance(raw, bytes):
        raise PasskeyError("The passkey reply was not readable.")
    _, count = _auth_data(raw, rp_id, created=True)
    if len(raw) < 55:
        raise PasskeyError("The passkey reply was not readable.")
    length = struct.unpack(">H", raw[53:55])[0]
    credential = raw[55:55 + length]
    if not 16 <= length <= 1023 or len(credential) != length:
        raise PasskeyError("The passkey reply was not readable.")
    cose, _ = cbor(raw, 55 + length)
    if not isinstance(cose, dict):
        raise PasskeyError("The passkey reply was not readable.")
    key = public_key(cose)
    der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return {"credential_id": b64(credential), "public_key": b64(der), "alg": cose[3], "sign_count": count}


def verify(*, stored: dict, credential_id: str, client_data_json: str, authenticator_data: str, signature: str,
           challenge: bytes, rp_id: str, origin: str) -> int:
    """Check a passkey sign-in against the stored passkey; returns the new signature counter."""
    if credential_id != stored.get("credential_id"):
        raise PasskeyError("This passkey is not the one paired with this phone.")
    client_raw, raw, signed = unb64(client_data_json), unb64(authenticator_data), unb64(signature)
    _client_data(client_raw, "webauthn.get", challenge, origin)
    _, count = _auth_data(raw, rp_id, created=False)
    previous = int(stored.get("sign_count") or 0)
    if (count or previous) and count <= previous:
        raise PasskeyError("This passkey may have been copied. Pair the phone again.")
    key = serialization.load_der_public_key(unb64(stored["public_key"]))
    message = raw + hashlib.sha256(client_raw).digest()
    try:
        if isinstance(key, ec.EllipticCurvePublicKey):
            key.verify(signed, message, ec.ECDSA(hashes.SHA256()))
        else:
            key.verify(signed, message, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise PasskeyError("The passkey did not match.") from None
    return count


def verify_device_signature(spki_b64: str, message: bytes, raw_signature: str) -> bool:
    """The phone's own non-extractable P-256 key (WebCrypto) signs refreshes: raw r||s, 64 bytes."""
    try:
        key = serialization.load_der_public_key(unb64(spki_b64))
        signed = unb64(raw_signature)
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1) or len(signed) != 64:
            return False
        key.verify(encode_dss_signature(int.from_bytes(signed[:32], "big"), int.from_bytes(signed[32:], "big")),
                   message, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, PasskeyError, ValueError, TypeError):
        return False
