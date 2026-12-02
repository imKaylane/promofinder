"""Product search and detail endpoints (backed by SerpApi Google Shopping)."""
import logging
from typing import Optional

import httpx
from fastapi import APIRouter, HTTPException, Query, status

from app.integrations.serpapi_shopping import SerpApiShoppingService

router = APIRouter(prefix="/products", tags=["products"])
logger = logging.getLogger(__name__)


@router.get("/search", response_model=dict)
async def search_products(
    q: str = Query(..., min_length=2, description="Search query"),
    min_price: Optional[float] = Query(None, ge=0),
    max_price: Optional[float] = Query(None, ge=0),
    condition: Optional[str] = Query(None),
    sort: str = Query("relevance"),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=50),
):
    """Search electronic components and peripherals live via SerpApi."""
    offset = (page - 1) * limit
    return await search_live(
        q=q,
        min_price=min_price,
        max_price=max_price,
        condition=condition,
        sort=sort,
        offset=offset,
        limit=limit,
    )


@router.get("/search/live", response_model=dict)
async def search_live(
    q: str = Query(..., min_length=2),
    min_price: Optional[float] = Query(None, ge=0),
    max_price: Optional[float] = Query(None, ge=0),
    condition: Optional[str] = Query(None),
    sort: str = Query("relevance"),
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=50),
):
    """Fetch PC hardware and peripherals live from SerpApi Google Shopping."""
    try:
        async with SerpApiShoppingService() as shopping:
            results = await shopping.search(
                query=q,
                min_price=min_price,
                max_price=max_price,
                condition=condition,
                sort=sort,
                offset=offset,
                limit=limit,
            )
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
    except (httpx.HTTPError, RuntimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Não foi possível consultar a SerpApi no momento.",
        ) from exc

    return {
        "query": q,
        "total": results.get("paging", {}).get("total", 0),
        "offset": offset,
        "limit": limit,
        "results": results.get("results", []),
    }


@router.get("/{product_id}", response_model=dict)
async def get_product(product_id: str):
    async with SerpApiShoppingService() as shopping:
        item = await shopping.get_item(product_id)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found.")
    return item


@router.get("/{product_id}/offers", response_model=list)
async def get_product_offers(product_id: str):
    async with SerpApiShoppingService() as shopping:
        item = await shopping.get_item(product_id)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found.")
    return [item]