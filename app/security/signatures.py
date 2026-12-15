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