import base64
import hashlib
import hmac


def compute_hmac_sha256(secret: str, payload: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_hmac_sha256(secret: str, payload: bytes, provided_signature: str) -> bool:
    if not provided_signature:
        return False
    expected = compute_hmac_sha256(secret, payload)
    clean_sig = provided_signature.removeprefix("sha256=").strip()
    return hmac.compare_digest(expected, clean_sig)


def verify_cashfree_hmac_base64(
    secret: str, timestamp: str, payload: bytes, provided_signature: str
) -> bool:
    """Verify Cashfree base64(HMAC-SHA256(secret, timestamp + raw_body))."""
    if not provided_signature or not timestamp:
        return False
    signed_bytes = timestamp.encode("utf-8") + payload
    digest = hmac.new(secret.encode("utf-8"), signed_bytes, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, provided_signature.strip())


def verify_phonepe_sha256_auth(
    username: str, password: str, provided_auth_header: str
) -> bool:
    """Verify PhonePe SHA-256(username:password) Authorization header."""
    if not provided_auth_header or not username or not password:
        return False
    expected = hashlib.sha256(f"{username}:{password}".encode("utf-8")).hexdigest()
    cleaned = provided_auth_header.removeprefix("SHA256 ").strip()
    return hmac.compare_digest(expected, cleaned)