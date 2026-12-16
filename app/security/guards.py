import ipaddress
from urllib.parse import urlsplit

_LIVE_KEY_PREFIXES = (
    "rzp_live_",
    "sk_live_",
    "pk_live_",
    "rk_live_",
    "cfsk_ma_prod_",
)


def validate_safe_http_url(url: str, *, field_name: str = "url") -> str:
    """Validate that a configured URL uses http(s) and does not target link-local or metadata IPs."""
    cleaned = url.strip()
    parts = urlsplit(cleaned)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ValueError(f"{field_name} must be a valid http(s) URL: {url!r}")

    host = (parts.hostname or "").strip().lower()
    if not host:
        raise ValueError(f"{field_name} is missing a hostname: {url!r}")

    if host in {"metadata.google.internal", "169.254.169.254"}:
        raise ValueError(f"{field_name} cannot target cloud metadata endpoints: {host}")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return cleaned.rstrip("/")

    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        raise ValueError(f"{field_name} cannot target restricted IP address: {host}")

    return cleaned.rstrip("/")


def assert_sandbox_safe_credentials(
    *,
    app_env: str,
    api_key: str = "",
    api_secret: str = "",
    provider: str = "",
) -> None:
    """Reject live-looking gateway keys when running in sandbox mode."""
    if app_env.strip().lower() != "sandbox":
        return

    norm_provider = provider.strip().lower()
    for label, value in (("api_key", api_key), ("api_secret", api_secret)):
        token = value.strip()
        if not token:
            continue
        lowered = token.lower()
        for prefix in _LIVE_KEY_PREFIXES:
            if lowered.startswith(prefix):
                raise ValueError(
                    f"Refusing live-looking {label} prefix '{prefix}' in sandbox environment"
                )
        if norm_provider == "payu" and lowered.startswith("prod"):
            raise ValueError(f"Refusing production PayU {label} in sandbox environment")
        if norm_provider == "phonepe" and label == "api_key":
            if not any(tag in token.upper() for tag in ("TEST", "SANDBOX", "UAT")):
                raise ValueError(
                    "PhonePe sandbox api_key must include TEST, SANDBOX, or UAT"
                )
