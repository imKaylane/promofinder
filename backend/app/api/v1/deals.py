"""Deals endpoint — ranked list of PC hardware and peripherals promotions via SerpApi."""
import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Optional

import httpx
from fastapi import APIRouter, HTTPException, Query, status

from app.integrations.serpapi_shopping import SerpApiShoppingService
from app.services.product_relevance import (
    is_product_in_deal_category,
    is_relevant_product,
)

router = APIRouter(prefix="/deals", tags=["deals"])
logger = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 1800
_deals_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

PC_QUERIES = ["placa de video rtx", "processador ryzen ssd nvme"]
PERIPHERAL_QUERIES = ["monitor gamer 144hz", "mouse gamer teclado mecanico"]


def _build_deal_dict(offer: Any, now_iso: str) -> dict[str, Any]:
    ext_id = offer.external_id or str(uuid.uuid4())
    deal_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"deal:{ext_id}"))
    product_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"product:{ext_id}"))

    current_price = float(offer.price) if offer.price is not None else 0.0
    original_price = float(offer.original_price) if offer.original_price is not None else None

    discount_percent: Optional[float] = None
    if original_price and original_price > current_price > 0:
        discount_percent = round(((original_price - current_price) / original_price) * 100, 1)

    if discount_percent and discount_percent >= 15:
        classification = "price_drop_detected"
    elif discount_percent and discount_percent > 0:
        classification = "potential_deal"
    else:
        classification = "regular_price"

    return {
        "id": deal_uuid,
        "product_id": product_uuid,
        "source": "serpapi",
        "external_id": ext_id,
        "product_url": offer.url,
        "current_price": current_price,
        "original_price": original_price,
        "currency": offer.currency or "BRL",
        "availability_status": "available",
        "condition": offer.condition or "new",
        "free_shipping": bool(offer.free_shipping),
        "seller_name": offer.seller_nickname or "Loja Parceira",
        "seller_reputation": offer.seller_reputation,
        "last_checked_at": now_iso,
        "discount_percent": discount_percent,
        "deal_classification": classification,
        "history_points": 0,
        "min_price_observed": current_price,
        "price_trend": "down" if discount_percent else "stable",
        "product": {
            "id": product_uuid,
            "name": offer.title,
            "title": offer.title,
            "brand": offer.brand,
            "model": offer.model,
            "image_url": offer.thumbnail,
            "thumbnail": offer.thumbnail,
            "category_id": None,
            "created_at": now_iso,
            "updated_at": now_iso,
        },
    }


@router.get("", response_model=list[dict[str, Any]])
async def list_deals(
    category_id: Optional[str] = Query(None, description="Optional category filter"),
    category: Optional[Literal["pc", "peripherals"]] = Query(
        None, description="Filter by product category"
    ),
    limit: int = Query(20, ge=1, le=50),
):
    """Fetch and rank live hardware and peripherals deals via SerpApi."""
    cache_key = category or "all"
    cached = _deals_cache.get(cache_key)
    if cached and (time.monotonic() - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1][:limit]

    if category == "pc":
        queries = PC_QUERIES
    elif category == "peripherals":
        queries = PERIPHERAL_QUERIES
    else:
        queries = [PC_QUERIES[0], PERIPHERAL_QUERIES[0]]

    per_query_limit = max(12, min(25, limit))
    now_iso = datetime.now(timezone.utc).isoformat()
    seen_ids: set[str] = set()
    deals: list[dict[str, Any]] = []

    try:
        async with SerpApiShoppingService() as shopping:
            responses = await asyncio.gather(
                *(shopping.search(query=q, offset=0, limit=per_query_limit) for q in queries),
                return_exceptions=True,
            )

            all_failed = True
            for resp in responses:
                if isinstance(resp, Exception):
                    logger.warning("SerpApi deals sub-query failed: %s", resp)
                    continue
                all_failed = False
                offers = shopping.normalise_results(resp.get("results", []))
                for offer in offers:
                    if not offer.external_id or offer.external_id in seen_ids:
                        continue
                    if not offer.title or not is_relevant_product(offer.title):
                        continue
                    if category and not is_product_in_deal_category(offer.title, category):
                        continue

                    seen_ids.add(offer.external_id)
                    deals.append(_build_deal_dict(offer, now_iso))

            if all_failed:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Não foi possível carregar ofertas da SerpApi.",
                )
    except HTTPException:
        raise
    except (httpx.HTTPError, PermissionError, RuntimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Falha ao consultar ofertas na SerpApi.",
        ) from exc

    deals.sort(
        key=lambda d: (
            d["discount_percent"] is not None,
            d["discount_percent"] or 0.0,
            d["free_shipping"],
        ),
        reverse=True,
    )

    _deals_cache[cache_key] = (time.monotonic(), deals)
    return deals[:limit]