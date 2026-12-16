from dataclasses import dataclass
import hashlib
import hmac
import json
from fastapi import HTTPException


@dataclass(frozen=True)
class ActorIdentity:
    actor_id: str
    actor_role: str


def require_role(actor_role: str, allowed_roles: set[str]) -> None:
    normalized = actor_role.strip().upper()
    if normalized not in allowed_roles:
        raise HTTPException(
            status_code=403,
            detail=f"Role '{normalized}' is not permitted; requires one of {sorted(allowed_roles)}",
        )


def hash_api_key(raw_key: str) -> str:
    """Return lowercase SHA-256 hex digest for API key comparison."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def sign_actor_token(secret: str, actor_id: str, actor_role: str) -> str:
    """Create an HMAC-signed bearer token `<actor_id>:<ROLE>:<hex_sig>`."""
    normalized_role = actor_role.strip().upper()
    payload = f"{actor_id}:{normalized_role}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return f"{actor_id}:{normalized_role}:{sig}"


def verify_actor_token(secret: str, token: str) -> ActorIdentity:
    """Validate an HMAC-signed bearer token and extract actor identity."""
    parts = token.split(":")
    if len(parts) != 3 or not parts[0] or not parts[1] or not parts[2]:
        raise HTTPException(status_code=401, detail="Malformed actor bearer token")
    actor_id, role, provided_sig = parts
    expected_sig = hmac.new(
        secret.encode("utf-8"), f"{actor_id}:{role}".encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected_sig, provided_sig):
        raise HTTPException(status_code=401, detail="Invalid actor bearer token signature")
    return ActorIdentity(actor_id=actor_id, actor_role=role.upper())


def resolve_actor_identity(
    *,
    auth_mode: str,
    x_actor_id: str | None,
    x_actor_role: str | None,
    x_api_key: str | None = None,
    authorization: str | None = None,
    api_keys_json: str = "{}",
    auth_hmac_secret: str = "",
) -> ActorIdentity:
    """
    Resolve caller identity under configured auth_mode:
    - `headers`: sandbox/test header mode (`X-Actor-Id`, `X-Actor-Role`)
    - `api_key`: validates `X-API-Key` against SHA-256 key map in `API_KEYS_JSON`
    - `hmac_token`: validates `Authorization: Bearer <actor_id>:<role>:<sig>`
    """
    mode = auth_mode.strip().lower()
    if mode == "headers":
        actor_id = (x_actor_id or "").strip()
        actor_role = (x_actor_role or "").strip().upper()
        if not actor_id or not actor_role:
            raise HTTPException(status_code=401, detail="Missing X-Actor-Id or X-Actor-Role header")
        return ActorIdentity(actor_id=actor_id, actor_role=actor_role)

    if mode == "api_key":
        if not x_api_key:
            raise HTTPException(status_code=401, detail="Missing X-API-Key header")
        try:
            key_map = json.loads(api_keys_json or "{}")
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=500, detail="Invalid API_KEYS_JSON configuration") from exc
        digest = hash_api_key(x_api_key.strip())
        entry = key_map.get(digest)
        if not isinstance(entry, dict) or "actor_id" not in entry or "role" not in entry:
            raise HTTPException(status_code=401, detail="Invalid X-API-Key credential")
        return ActorIdentity(
            actor_id=str(entry["actor_id"]),
            actor_role=str(entry["role"]).strip().upper(),
        )

    if mode == "hmac_token":
        if not auth_hmac_secret:
            raise HTTPException(status_code=500, detail="AUTH_HMAC_SECRET is not configured")
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Missing Bearer authorization token")
        token = authorization[7:].strip()
        return verify_actor_token(auth_hmac_secret, token)

    raise HTTPException(status_code=500, detail=f"Unsupported AUTH_MODE: {auth_mode}")