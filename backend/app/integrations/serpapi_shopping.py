"""
SerpApiShoppingService — integration with SerpApi Google Shopping (Brazil),
restricted to PC hardware, electronic components, and peripherals.
"""

import hashlib
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.config import settings
from app.services.product_relevance import (
    is_allowed_search_query,
    is_relevant_product,
)

logger = logging.getLogger(__name__)

SERPAPI_SEARCH_URL = "https://serpapi.com/search.json"

_KNOWN_BRANDS = (
    "NVIDIA", "AMD", "Intel", "ASUS", "MSI", "Gigabyte", "ASRock", "GALAX",
    "Zotac", "Sapphire", "XFX", "PowerColor", "Corsair", "Kingston", "Crucial",
    "Samsung", "Western Digital", "WD", "Seagate", "Logitech", "Razer", "HyperX",
    "Redragon", "Fallen", "SteelSeries", "Cooler Master", "NZXT", "Thermaltake",
    "DeepCool", "Noctua", "LG", "AOC", "Dell", "Acer", "BenQ", "SuperFrame",
    "Pichau", "Rise Mode", "Husky", "Mancer", "KaBuM", "Lenovo", "HP", "Arduino",
    "Raspberry Pi", "TP-Link", "D-Link", "Intelbras", "UGREEN", "Baseus",
)

# Cache em memória para evitar gastar créditos repetidos da SerpApi
_search_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_item_cache: Dict[str, Dict[str, Any]] = {}


class ShoppingOffer:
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


def _parse_brl_price(raw_price: Any) -> Optional[float]:
    if isinstance(raw_price, (int, float)):
        val = float(raw_price)
        return val if val > 0 else None
    if not isinstance(raw_price, str):
        return None
    cleaned = re.sub(r"[^\d,.]", "", raw_price).strip()
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        val = float(cleaned)
        return val if val > 0 else None
    except ValueError:
        return None


def _extract_brand(title: str) -> Optional[str]:
    lower_title = title.lower()
    for brand in _KNOWN_BRANDS:
        if re.search(rf"\b{re.escape(brand.lower())}\b", lower_title):
            return brand
    return None


def _build_item_id(raw: Dict[str, Any], title: str, source: str, price: float) -> str:
    pid = raw.get("product_id")
    if pid:
        return f"serp_{pid}"
    digest = hashlib.sha1(f"{title}|{source}|{price}".encode("utf-8")).hexdigest()[:16]
    return f"serp_{digest}"


class SerpApiShoppingService:
    def __init__(self):
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(20.0))
        return self

    async def __aexit__(self, *_):
        if self._client:
            await self._client.aclose()
            self._client = None

    def _get_api_key(self) -> str:
        api_key = (settings.SERPAPI_API_KEY or "").strip()
        if not api_key:
            raise PermissionError(
                "SERPAPI_API_KEY não configurada no arquivo .env."
            )
        return api_key

    def _map_shopping_item(self, raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        title = (raw.get("title") or "").strip()
        if not title or not is_relevant_product(title):
            return None

        price = _parse_brl_price(raw.get("extracted_price")) or _parse_brl_price(raw.get("price"))
        if price is None:
            return None

        original_price = (
            _parse_brl_price(raw.get("extracted_old_price"))
            or _parse_brl_price(raw.get("old_price"))
        )
        if original_price is not None and original_price <= price:
            original_price = None

        source = (raw.get("source") or "Loja Parceira").strip()
        item_id = _build_item_id(raw, title, source, price)
        link = (
            raw.get("link")
            or raw.get("product_link")
            or f"https://www.google.com.br/search?tbm=shop&q={title}"
        )
        thumbnail = (raw.get("thumbnail") or "").replace("http://", "https://")

        second_hand = (raw.get("second_hand_condition") or "").lower()
        condition = "used" if ("usado" in second_hand or "used" in second_hand) else "new"

        delivery_text = " ".join(
            [str(raw.get("delivery") or "")] + [str(ext) for ext in (raw.get("extensions") or [])]
        ).lower()
        free_shipping = any(
            phrase in delivery_text
            for phrase in ("frete grátis", "frete gratis", "entrega gratuita", "free delivery")
        )

        rating = raw.get("rating")
        rep_level = "5_green" if isinstance(rating, (int, float)) and rating >= 4.4 else None
        brand = _extract_brand(title)

        attributes = []
        if brand:
            attributes.append({"id": "BRAND", "value_name": brand})

        mapped = {
            "id": item_id,
            "item_id": item_id,
            "product_id": item_id,
            "title": title,
            "price": price,
            "original_price": original_price,
            "currency_id": "BRL",
            "permalink": link,
            "thumbnail": thumbnail,
            "category_id": "MLB1648",
            "condition": condition,
            "available_quantity": 1,
            "shipping": {"free_shipping": free_shipping},
            "seller": {
                "id": re.sub(r"[^a-z0-9]+", "_", source.lower()).strip("_") or "store",
                "nickname": source,
                "seller_reputation": {"level_id": rep_level} if rep_level else {},
            },
            "attributes": attributes,
            "source": "serpapi",
        }
        _item_cache[item_id] = mapped
        return mapped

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
        limit: int = 20,
    ) -> Dict[str, Any]:
        clean_query = (query or "").strip()
        requested_limit = min(max(limit, 1), 50)

        if not is_allowed_search_query(clean_query):
            return {
                "results": [],
                "paging": {"total": 0, "offset": offset, "limit": requested_limit},
            }

        api_key = self._get_api_key()
        cache_key = f"{clean_query.lower()}|{condition or ''}|{sort or ''}"
        now = time.monotonic()
        cached = _search_cache.get(cache_key)

        if cached and (now - cached[0]) < settings.SERPAPI_CACHE_TTL_SECONDS:
            items = list(cached[1])
        else:
            assert self._client, "Use SerpApiShoppingService as async context manager"
            tbs_parts = ["mr:1"]
            if condition == "new":
                tbs_parts.append("new:1")
            elif condition == "used":
                tbs_parts.append("used:1")
            if sort == "price_asc":
                tbs_parts.append("p_ord:p")
            elif sort == "price_desc":
                tbs_parts.append("p_ord:pd")

            params: Dict[str, Any] = {
                "engine": "google_shopping",
                "q": clean_query,
                "gl": settings.SERPAPI_COUNTRY,
                "hl": settings.SERPAPI_LANGUAGE,
                "location": settings.SERPAPI_LOCATION,
                "num": 40,
                "api_key": api_key,
            }
            if len(tbs_parts) > 1:
                params["tbs"] = ",".join(tbs_parts)

            logger.info("SerpApi Google Shopping search: q=%r", clean_query)
            resp = await self._client.get(SERPAPI_SEARCH_URL, params=params)
            if resp.status_code in (401, 403):
                raise PermissionError("Chave SERPAPI_API_KEY inválida ou sem permissão.")
            if resp.status_code == 429:
                raise RuntimeError("Limite de buscas da SerpApi atingido.")
            resp.raise_for_status()

            payload = resp.json()
            if payload.get("error"):
                raise RuntimeError(f"SerpApi erro: {payload['error']}")

            raw_results = payload.get("shopping_results") or []
            items = []
            seen_ids = set()
            for raw in raw_results:
                mapped = self._map_shopping_item(raw)
                if mapped and mapped["id"] not in seen_ids:
                    seen_ids.add(mapped["id"])
                    items.append(mapped)

            _search_cache[cache_key] = (now, items)

        # Filtros locais determinísticos
        filtered = items
        if min_price is not None:
            filtered = [i for i in filtered if i["price"] >= min_price]
        if max_price is not None:
            filtered = [i for i in filtered if i["price"] <= max_price]
        if condition in ("new", "used"):
            filtered = [i for i in filtered if i.get("condition") == condition]

        if sort == "price_asc":
            filtered = sorted(filtered, key=lambda i: i["price"])
        elif sort == "price_desc":
            filtered = sorted(filtered, key=lambda i: i["price"], reverse=True)

        sliced = filtered[offset : offset + requested_limit]
        return {
            "results": sliced,
            "paging": {
                "total": len(filtered),
                "offset": offset,
                "limit": requested_limit,
            },
        }

    async def get_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        return _item_cache.get(item_id)

    async def get_items_batch(self, item_ids: List[str]) -> List[Dict[str, Any]]:
        return [_item_cache[iid] for iid in item_ids if iid in _item_cache]

    @staticmethod
    def normalise_result(raw: Dict[str, Any]) -> ShoppingOffer:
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
        return ShoppingOffer(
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
    def normalise_results(cls, raw_results: List[Dict[str, Any]]) -> List[ShoppingOffer]:
        return [cls.normalise_result(r) for r in raw_results]