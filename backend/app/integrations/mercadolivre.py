"""
MercadoLivreService — centralised integration with the official MELI API (MLB).
All HTTP calls to api.mercadolibre.com go through this module only.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
from redis.exceptions import RedisError
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.core.config import settings
from app.integrations.mercadolivre_oauth import MercadoLivreOAuth
from app.services.product_relevance import is_relevant_product

logger = logging.getLogger(__name__)

MELI_BASE = "https://api.mercadolibre.com"
MELI_OAUTH = "https://api.mercadolibre.com/oauth/token"


class MeliOffer:
    __slots__ = (
        "external_id", "title", "brand", "model",
        "price", "original_price", "currency",
        "url", "thumbnail", "category_id",
        "condition", "available_quantity",
        "free_shipping", "seller_id", "seller_nickname", "seller_reputation",
    )

    def __init__(self, **kwargs):
        for key in self.__slots__:
            setattr(self, key, kwargs.get(key))


class _TokenCache:
    def __init__(self):
        self._access_token: Optional[str] = None
        self._expires_at: Optional[datetime] = None

    def set(self, token: str, expires_in: int):
        self._access_token = token
        self._expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in - 60)

    def get(self) -> Optional[str]:
        if self._access_token and datetime.now(timezone.utc) < self._expires_at:
            return self._access_token
        return None

    def clear(self):
        self._access_token = None
        self._expires_at = None


_token_cache = _TokenCache()


class MercadoLivreService:
    def __init__(self):
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(
            base_url=MELI_BASE,
            timeout=httpx.Timeout(15.0),
        )
        return self

    async def __aexit__(self, *_):
        if self._client:
            await self._client.aclose()
            self._client = None

    async def _get_app_token(self) -> Optional[str]:
        if not settings.MELI_CLIENT_ID or not settings.MELI_CLIENT_SECRET:
            return None
        cached = _token_cache.get()
        if cached:
            return cached
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                MELI_OAUTH,
                data={
                    "grant_type": "client_credentials",
                    "client_id": settings.MELI_CLIENT_ID.strip(),
                    "client_secret": settings.MELI_CLIENT_SECRET.strip(),
                },
            )
        if resp.status_code == 200:
            data = resp.json()
            _token_cache.set(data["access_token"], data.get("expires_in", 21600))
            return _token_cache.get()
        return None

    def _auth_headers(self, token: Optional[str]) -> dict:
        return {"Authorization": f"Bearer {token}"} if token else {}

    @retry(
        retry=retry_if_exception(
            lambda exc: isinstance(exc, httpx.RequestError)
            or (
                isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code == 429
            )
        ),
        stop=stop_after_attempt(2),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=2),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    async def _get(self, path: str, params: Optional[dict] = None, token: Optional[str] = None) -> dict:
        assert self._client, "Use MercadoLivreService as async context manager"
        resp = await self._client.get(path, params=params, headers=self._auth_headers(token))
        if resp.status_code == 401:
            _token_cache.clear()
            raise httpx.HTTPStatusError("401", request=resp.request, response=resp)
        if resp.status_code == 403:
            raise PermissionError(f"MELI 403 on {path}")
        if resp.status_code == 429:
            retry_after = int(resp.headers.get("Retry-After", "3"))
            await asyncio.sleep(retry_after)
            raise httpx.HTTPStatusError("429", request=resp.request, response=resp)
        resp.raise_for_status()
        return resp.json()

    async def _search_site_items(
        self,
        query: str,
        *,
        token: Optional[str],
        category: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        condition: Optional[str] = None,
        sort: Optional[str] = None,
        offset: int = 0,
        limit: int = 50,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "q": query,
            "offset": offset,
            "limit": min(max(limit, 1), 50),
        }
        if category:
            params["category"] = category
        if min_price is not None or max_price is not None:
            low = int(min_price) if min_price is not None else "*"
            high = int(max_price) if max_price is not None else "*"
            params["price"] = f"{low}-{high}"
        if condition in ("new", "used"):
            params["condition"] = condition
        if sort in ("price_asc", "price_desc"):
            params["sort"] = sort

        data = await self._get(f"/sites/{settings.MELI_SITE_ID}/search", params=params, token=token)
        raw_results = data.get("results") or []
        filtered: List[Dict[str, Any]] = []

        for item in raw_results:
            price = item.get("price")
            title = item.get("title")
            if price is None or not is_relevant_product(title):
                continue
            if min_price is not None and price < min_price:
                continue
            if max_price is not None and price > max_price:
                continue

            thumb = (item.get("thumbnail") or "").replace("http://", "https://")
            filtered.append({
                **item,
                "thumbnail": thumb,
            })

        return {
            "results": filtered,
            "paging": {
                "total": (data.get("paging") or {}).get("total", len(filtered)),
                "offset": offset,
                "limit": params["limit"],
            },
        }

    async def _search_catalog_products(
        self,
        query: str,
        *,
        token: Optional[str],
        category: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        condition: Optional[str] = None,
        sort: Optional[str] = None,
        offset: int = 0,
        limit: int = 50,
    ) -> Dict[str, Any]:
        requested_limit = min(max(limit, 1), 50)
        target_count = offset + requested_limit
        max_products_to_scan = min(150, max(60, target_count * 3))
        page_size = 50
        product_offset = 0
        scanned_products = 0
        seen_product_ids = set()
        offers_by_id: Dict[str, Dict[str, Any]] = {}
        semaphore = asyncio.Semaphore(6)

        async def fetch_product_offer(product: Dict[str, Any]) -> Dict[str, Any]:
            product_id = product.get("id")
            winner = product.get("buy_box_winner")
            detail = product

            if not (isinstance(winner, dict) and winner.get("price") is not None) and product_id:
                async with semaphore:
                    try:
                        detail = await self._get(f"/products/{product_id}", token=token)
                        winner = detail.get("buy_box_winner")
                        if not (isinstance(winner, dict) and winner.get("price") is not None):
                            children = detail.get("children_ids") or []
                            if children:
                                child_detail = await self._get(f"/products/{children[0]}", token=token)
                                child_winner = child_detail.get("buy_box_winner")
                                if isinstance(child_winner, dict) and child_winner.get("price") is not None:
                                    detail = child_detail
                                    winner = child_winner
                                    product_id = children[0]
                    except (PermissionError, httpx.HTTPError):
                        return {}

            if not isinstance(winner, dict) or winner.get("price") is None:
                return {}

            pictures = detail.get("pictures") or product.get("pictures") or []
            picture = next((img for img in pictures if img.get("url")), {})
            thumb = (picture.get("url") or "").replace("http://", "https://")
            offer_id = winner.get("item_id") or product_id
            permalink = (
                winner.get("permalink")
                or detail.get("permalink")
                or product.get("permalink")
                or f"https://www.mercadolivre.com.br/p/{product_id}"
            )

            return {
                "id": offer_id,
                "item_id": offer_id,
                "product_id": product_id,
                "title": detail.get("name") or product.get("name"),
                "price": winner.get("price"),
                "original_price": winner.get("original_price"),
                "currency_id": winner.get("currency_id", "BRL"),
                "permalink": permalink,
                "thumbnail": thumb,
                "category_id": winner.get("category_id") or detail.get("category_id"),
                "condition": winner.get("condition", "new"),
                "available_quantity": winner.get("available_quantity"),
                "shipping": winner.get("shipping") or {},
                "seller": {"id": winner.get("seller_id")},
                "attributes": detail.get("attributes") or product.get("attributes") or [],
            }

        while scanned_products < max_products_to_scan and len(offers_by_id) < target_count:
            products = await self._get(
                "/products/search",
                params={
                    "site_id": settings.MELI_SITE_ID,
                    "q": query,
                    "offset": product_offset,
                    "limit": min(page_size, max_products_to_scan - scanned_products),
                    "status": "active",
                },
                token=token,
            )
            page_products = products.get("results", [])
            if not page_products:
                break

            page_ids = {p.get("id") for p in page_products if p.get("id")}
            if page_ids and page_ids.issubset(seen_product_ids):
                break
            new_products = [
                p for p in page_products
                if (not p.get("id") or p.get("id") not in seen_product_ids)
                and is_relevant_product(p.get("name"))
            ]
            seen_product_ids.update(page_ids)

            resolved_offers = await asyncio.gather(*(fetch_product_offer(p) for p in new_products))
            for offer in resolved_offers:
                offer_id = offer.get("id")
                price = offer.get("price")
                if not offer_id or price is None:
                    continue
                if category and offer.get("category_id") != category:
                    continue
                if min_price is not None and price < min_price:
                    continue
                if max_price is not None and price > max_price:
                    continue
                if condition in ("new", "used") and offer.get("condition") != condition:
                    continue
                offers_by_id[offer_id] = offer

            scanned_products += len(page_products)
            product_offset += len(page_products)
            product_total = (products.get("paging") or {}).get("total")
            if product_total is not None and product_offset >= product_total:
                break

        offers = list(offers_by_id.values())
        if sort == "price_asc":
            offers.sort(key=lambda o: o["price"])
        elif sort == "price_desc":
            offers.sort(key=lambda o: o["price"], reverse=True)

        return {
            "results": offers[offset:target_count],
            "paging": {
                "total": len(offers),
                "offset": offset,
                "limit": requested_limit,
            },
        }

    async def search(
        self,
        query: str,
        *,
        category: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        condition: Optional[str] = None,
        sort: Optional[str] = None,
        offset: int = 0,
        limit: int = 50,
    ) -> Dict[str, Any]:
        user_token = None
        try:
            user_token = await MercadoLivreOAuth().get_access_token()
        except (RedisError, Exception) as exc:
            logger.warning("OAuth user token unavailable: %s", exc)

        token = user_token
        if not token:
            try:
                token = await self._get_app_token()
            except httpx.HTTPError:
                token = None

        logger.info("MELI search: q=%r user_oauth=%s app_token=%s", query, bool(user_token), bool(token))
        try:
            return await self._search_site_items(
                query,
                token=token,
                category=category,
                min_price=min_price,
                max_price=max_price,
                condition=condition,
                sort=sort,
                offset=offset,
                limit=limit,
            )
        except PermissionError:
            logger.info("/sites/MLB/search returned 403; falling back to /products/search")
            return await self._search_catalog_products(
                query,
                token=token,
                category=category,
                min_price=min_price,
                max_price=max_price,
                condition=condition,
                sort=sort,
                offset=offset,
                limit=limit,
            )

    async def get_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        try:
            return await self._get(f"/items/{item_id}")
        except (PermissionError, httpx.HTTPStatusError):
            return None

    async def get_items_batch(self, item_ids: List[str]) -> List[Dict[str, Any]]:
        if not item_ids:
            return []
        results = []
        for chunk in [item_ids[i:i + 20] for i in range(0, len(item_ids), 20)]:
            token = await self._get_app_token()
            try:
                data = await self._get("/items", params={"ids": ",".join(chunk)}, token=token)
            except (PermissionError, httpx.HTTPError):
                continue
            if isinstance(data, list):
                for item in data:
                    if item.get("code") == 200 and item.get("body"):
                        results.append(item["body"])
        return results

    async def get_categories(self) -> List[Dict[str, Any]]:
        data = await self._get(f"/sites/{settings.MELI_SITE_ID}/categories")
        return data if isinstance(data, list) else []

    @staticmethod
    def normalise_result(raw: Dict[str, Any]) -> MeliOffer:
        shipping = raw.get("shipping") or {}
        seller = raw.get("seller") or {}
        seller_rep = (seller.get("seller_reputation") or {}).get("level_id")
        brand = None
        model = None
        for attr in raw.get("attributes") or []:
            aid = attr.get("id", "")
            val = attr.get("value_name")
            if aid == "BRAND" and val:
                brand = val
            elif aid in ("MODEL", "ALPHANUMERIC_MODEL") and val:
                model = val
        return MeliOffer(
            external_id=raw.get("id"),
            title=raw.get("title"),
            brand=brand,
            model=model,
            price=raw.get("price"),
            original_price=raw.get("original_price"),
            currency=raw.get("currency_id", "BRL"),
            url=raw.get("permalink"),
            thumbnail=raw.get("thumbnail"),
            category_id=raw.get("category_id"),
            condition=raw.get("condition", "new"),
            available_quantity=raw.get("available_quantity"),
            free_shipping=shipping.get("free_shipping", False),
            seller_id=str(seller.get("id")) if seller.get("id") else None,
            seller_nickname=seller.get("nickname"),
            seller_reputation=seller_rep,
        )

    @classmethod
    def normalise_results(cls, raw_results: List[Dict[str, Any]]) -> List[MeliOffer]:
        return [cls.normalise_result(r) for r in raw_results]

    """Compatibility bridge redirecting legacy MercadoLivreService imports to SerpApi."""

    from app.integrations.serpapi_shopping import (
        SerpApiShoppingService as MercadoLivreService,
        ShoppingOffer as MeliOffer,
    )

    __all__ = ["MercadoLivreService", "MeliOffer"]