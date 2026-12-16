from typing import Any
import asyncpg

from app.adapters.base import BasePaymentAdapter
from app.adapters.grant_ledger import GrantLedgerAdapter
from app.adapters.offline_bank import OfflineBankAdapter
from app.adapters.online_gateway import OnlineGatewayAdapter


def build_adapter_registry(
    *,
    config: dict[str, Any],
    db_pool: asyncpg.Pool,
    webhook_secret: str,
    gateway_api_base_url: str | None = None,
    gateway_api_key: str | None = None,
    gateway_api_secret: str | None = None,
) -> dict[str, BasePaymentAdapter]:
    adapters_cfg = config.get("adapters", {})
    registry: dict[str, BasePaymentAdapter] = {}

    if adapters_cfg.get("online_gateway", {}).get("enabled", True):
        registry["online_gateway"] = OnlineGatewayAdapter(
            config=adapters_cfg.get("online_gateway", {}),
            webhook_secret=webhook_secret,
            api_base_url=gateway_api_base_url or None,
            api_key=gateway_api_key or None,
            api_secret=gateway_api_secret or None,
        )

    if adapters_cfg.get("offline_bank", {}).get("enabled", True):
        registry["offline_bank"] = OfflineBankAdapter(
            config=adapters_cfg.get("offline_bank", {}),
        )

    if adapters_cfg.get("grant_ledger", {}).get("enabled", True):
        registry["grant_ledger"] = GrantLedgerAdapter(
            config=adapters_cfg.get("grant_ledger", {}),
            db_pool=db_pool,
        )

    return registry