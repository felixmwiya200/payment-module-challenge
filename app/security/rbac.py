from fastapi import HTTPException


def require_role(actor_role: str, allowed_roles: set[str]) -> None:
    normalized = actor_role.strip().upper()
    if normalized not in allowed_roles:
        raise HTTPException(
            status_code=403,
            detail=f"Role '{normalized}' is not permitted; requires one of {sorted(allowed_roles)}",
        )