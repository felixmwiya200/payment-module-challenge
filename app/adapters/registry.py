from typing import Any
import asyncpg

from app.adapters.base import BasePaymentAdapter
from app.adapters.grant_ledger import GrantLedgerAdapter
from app.adapters.offline_bank import OfflineBankAdapter
from app.adapters.online_gateway import OnlineGatewayAdapter
from app.core.models import AdapterDiagnostic
from app.core.state_machine import PaymentMode
from app.security.guards import assert_sandbox_safe_credentials


class AdapterRegistry:
    """Typed registry for payment adapters with mode validation and health diagnostics."""

    def __init__(self, adapters: dict[str, BasePaymentAdapter] | None = None) -> None:
        self._adapters: dict[str, BasePaymentAdapter] = dict(adapters or {})

    def register(self, adapter: BasePaymentAdapter, *, name: str | None = None) -> None:
        key = (name or adapter.adapter_name).strip()
        if not key:
            raise ValueError("Adapter name must not be empty")
        self._adapters[key] = adapter

    def get(self, adapter_name: str) -> BasePaymentAdapter | None:
        return self._adapters.get(adapter_name)

    def resolve(
        self, adapter_name: str, *, expected_mode: PaymentMode | None = None
    ) -> BasePaymentAdapter:
        adapter = self._adapters.get(adapter_name)
        if not adapter:
            raise ValueError(f"Unknown or disabled payment adapter: '{adapter_name}'")
        if expected_mode is not None and adapter.mode != expected_mode:
            raise ValueError(
                f"Adapter '{adapter_name}' supports mode '{adapter.mode.value}', "
                f"not '{expected_mode.value}'"
            )
        return adapter

    def as_dict(self) -> dict[str, BasePaymentAdapter]:
        return dict(self._adapters)

    def diagnostics(self) -> list[AdapterDiagnostic]:
        return [
            AdapterDiagnostic(adapter_name=name, payment_mode=adapter.mode, enabled=True)
            for name, adapter in sorted(self._adapters.items())
        ]

    @classmethod
    def from_config(
        cls,
        *,
        config: dict[str, Any],
        db_pool: asyncpg.Pool,
        webhook_secret: str,
        app_env: str = "sandbox",
        gateway_api_base_url: str | None = None,
        gateway_api_key: str | None = None,
        gateway_api_secret: str | None = None,
    ) -> "AdapterRegistry":
        adapters_cfg = config.get("adapters", {})
        registry = cls()

        if adapters_cfg.get("online_gateway", {}).get("enabled", True):
            gw_cfg = adapters_cfg.get("online_gateway", {})
            assert_sandbox_safe_credentials(
                app_env=app_env,
                api_key=gateway_api_key or str(gw_cfg.get("api_key", "")),
                api_secret=gateway_api_secret or str(gw_cfg.get("api_secret", "")),
                provider=str(gw_cfg.get("provider", "")),
            )
            registry.register(
                OnlineGatewayAdapter(
                    config=gw_cfg,
                    webhook_secret=webhook_secret,
                    api_base_url=gateway_api_base_url or None,
                    api_key=gateway_api_key or None,
                    api_secret=gateway_api_secret or None,
                ),
                name="online_gateway",
            )

        if adapters_cfg.get("offline_bank", {}).get("enabled", True):
            registry.register(
                OfflineBankAdapter(config=adapters_cfg.get("offline_bank", {})),
                name="offline_bank",
            )

        if adapters_cfg.get("grant_ledger", {}).get("enabled", True):
            registry.register(
                GrantLedgerAdapter(
                    config=adapters_cfg.get("grant_ledger", {}),
                    db_pool=db_pool,
                ),
                name="grant_ledger",
            )

        return registry


def build_adapter_registry(
    *,
    config: dict[str, Any],
    db_pool: asyncpg.Pool,
    webhook_secret: str,
    app_env: str = "sandbox",
    gateway_api_base_url: str | None = None,
    gateway_api_key: str | None = None,
    gateway_api_secret: str | None = None,
) -> dict[str, BasePaymentAdapter]:
    return AdapterRegistry.from_config(
        config=config,
        db_pool=db_pool,
        webhook_secret=webhook_secret,
        app_env=app_env,
        gateway_api_base_url=gateway_api_base_url,
        gateway_api_key=gateway_api_key,
        gateway_api_secret=gateway_api_secret,
    ).as_dict()
