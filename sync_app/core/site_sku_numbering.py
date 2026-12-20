"""کد تکراری دو دیتابیس روی یک سایت: کالای اول همان کد را دارد، بعدی ‎-1 و ‎-2.

شماره فقط وقتی اضافه می‌شود که کالای موجود مال دیتابیس دیگری باشد.
کد نرم‌افزار برای ثبت سفارش از لینک همان پروفایل خوانده می‌شود.
"""

from __future__ import annotations

ERP_SKU_META = "peecha_erp_sku"
_MAX_INDEX = 20


def numbered_site_sku(erp_sku: str, index: int, limit: int = 64) -> str:
    raw = str(erp_sku or "").strip()
    if not raw or index <= 0:
        return raw
    suffix = f"-{index}"
    if len(raw) + len(suffix) > limit:
        raw = raw[: max(1, limit - len(suffix))].rstrip("-")
    return f"{raw}{suffix}"


def collision_index(site_sku: str, erp_sku: str) -> int | None:
    """۰ یعنی خود کد. ۱ یعنی کد-1. اگر پسوند شمارهٔ برخورد نباشد، None."""
    site = str(site_sku or "").strip()
    raw = str(erp_sku or "").strip()
    if not site or not raw:
        return None
    if site.casefold() == raw.casefold():
        return 0
    prefix = raw + "-"
    if not site.casefold().startswith(prefix.casefold()):
        return None
    tail = site[len(prefix):]
    if tail.isdigit() and int(tail) > 0:
        return int(tail)
    return None


def pick_site_sku(erp_sku: str, find_row, is_other, *, limit: int = _MAX_INDEX) -> tuple[str, dict | None]:
    """اولین کد آزاد، یا کد خودِ همین دیتابیس. ردیف دیتابیس دیگر رد می‌شود."""
    raw = str(erp_sku or "").strip()
    if not raw:
        return "", None
    for index in range(0, limit + 1):
        candidate = numbered_site_sku(raw, index)
        row = find_row(candidate) if candidate else None
        if not row:
            return candidate, None
        if is_other(row):
            continue
        return candidate, row
    return numbered_site_sku(raw, limit + 1), None


def row_is_other_database(row: dict | None) -> bool:
    if not isinstance(row, dict):
        return False
    from sync_app.core.sync_utils import (
        _database_scope_token,
        product_ids_owned_by_other_databases,
        source_database_on_product,
    )

    current = _database_scope_token()
    stamped = source_database_on_product(row)
    if current and stamped:
        return stamped.casefold() != current.casefold()
    try:
        pid = int(row.get("id") or 0)
    except (TypeError, ValueError):
        pid = 0
    return bool(pid and pid in product_ids_owned_by_other_databases())


def attach_erp_sku_meta(payload: dict, erp_sku: str) -> dict:
    if not isinstance(payload, dict):
        return payload
    raw = str(erp_sku or "").strip()
    if not raw:
        return payload
    meta = [
        item for item in (payload.get("meta_data") or [])
        if not (isinstance(item, dict) and str(item.get("key") or "") == ERP_SKU_META)
    ]
    meta.append({"key": ERP_SKU_META, "value": raw})
    payload["meta_data"] = meta
    return payload
