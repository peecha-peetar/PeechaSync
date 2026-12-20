"""شناسه‌های سایت که پروفایل دیگری برای همین فروشگاه لینک کرده است.

کالا، متغیر، دسته‌بندی و ویژگی هر کدام یک شناسهٔ سایت دارند.
اگر آن شناسه در فایل لینک پروفایل دیگر باشد، این پروفایل حق نوشتن روی آن را ندارد.
"""

from __future__ import annotations

import json
import os

_KINDS = ("products", "categories", "attributes", "variations")
_CACHE: tuple | None = None
_BLOCKED = 0

_FILES = (
    ("product_woo_map.json", "products", "values"),
    ("sepidar_product_map.json", "products", "values"),
    ("category_map.json", "categories", "values"),
    ("sepidar_category_map.json", "categories", "keys"),
    ("attr_id_map.json", "attributes", "values"),
    ("variation_woo_map.json", "variations", "variations"),
)


def clear_ownership_cache() -> None:
    global _CACHE
    _CACHE = None


def note_blocked_link() -> None:
    global _BLOCKED
    _BLOCKED += 1


def take_blocked_links() -> int:
    global _BLOCKED
    count = _BLOCKED
    _BLOCKED = 0
    return count


def _as_int(value) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number or None


def absorb_link_file(claims: dict, filename: str, data) -> None:
    """یک فایل لینک را به مجموعهٔ شناسه‌های مالِ پروفایل دیگر اضافه می‌کند."""
    spec = next((item for item in _FILES if item[0] == filename), None)
    if spec is None or not isinstance(data, dict):
        return
    _kind, mode = spec[1], spec[2]
    if mode == "keys":
        values = data.keys()
    elif mode == "values":
        values = data.values()
    else:
        values = None
    if values is not None:
        for value in values:
            number = _as_int(value)
            if number:
                claims[_kind].add(number)
        return
    for value in data.values():
        if isinstance(value, dict):
            number = _as_int(value.get("id"))
            site_sku = str(value.get("site_sku") or "").strip()
            if site_sku:
                claims["variation_skus"].add(site_sku.casefold())
        else:
            number = _as_int(value)
        if number:
            claims["variations"].add(number)


def empty_claims() -> dict:
    return {
        "products": set(),
        "categories": set(),
        "attributes": set(),
        "variations": set(),
        "variation_skus": set(),
    }


def _scan_other_profiles() -> dict:
    claims = empty_claims()
    try:
        from sync_app.core.integrations.commerce_provider import store_platform
        from sync_app.core.integrations.erp_provider import erp_schema_family
        from sync_app.core.secure_config_loader import load_secure_config
        from sync_app.core.sync_utils import (
            _database_scope_token,
            _normalize_scope_url,
            _site_scope_key,
            app_dir,
            current_source_erp,
        )
        from sync_app.core.user_profile import data_root

        cfg = load_secure_config(None) or {}
        platform = store_platform(cfg)
        url_key = "PS_URL" if platform == "prestashop" else "WC_URL"
        current_site = (
            platform,
            _normalize_scope_url(str(cfg.get(url_key) or ""), platform),
        )
        current_db = _database_scope_token(cfg)
        current_erp = current_source_erp(cfg)
        current_family = erp_schema_family(cfg)
        root = data_root()
        current_name = os.path.basename(os.path.normpath(app_dir()))
        current_key = _site_scope_key()
        if not os.path.isdir(root):
            return claims
        for name in os.listdir(root):
            if name in {current_key, current_name, "shared", "profiles"} or name.startswith(("_", ".")):
                continue
            scope_dir = os.path.join(root, name)
            try:
                with open(os.path.join(scope_dir, "scope.json"), "r", encoding="utf-8") as handle:
                    marker = json.load(handle)
            except Exception:
                continue
            if not isinstance(marker, dict):
                continue
            marker_platform = str(marker.get("platform") or "")
            marker_site = (
                marker_platform,
                _normalize_scope_url(str(marker.get("url") or ""), marker_platform),
            )
            if marker_site != current_site:
                continue
            marker_provider = str(marker.get("erp_provider") or "").strip().lower()
            marker_family = str(marker.get("erp_family") or "")
            marker_db = str(marker.get("database") or "")
            same_db = bool(current_db) and marker_db == current_db
            if marker_provider:
                if marker_provider == current_erp and (same_db or not current_db):
                    continue
            elif marker_family == current_family and (same_db or not current_db):
                continue
            for filename, _kind, _mode in _FILES:
                path = os.path.join(scope_dir, filename)
                try:
                    with open(path, "r", encoding="utf-8") as handle:
                        data = json.load(handle)
                except Exception:
                    continue
                absorb_link_file(claims, filename, data)
    except Exception:
        return empty_claims()
    return claims


def other_claims() -> dict:
    global _CACHE
    from sync_app.core.sync_utils import _database_scope_token, _site_scope_key, app_dir

    key = (
        _site_scope_key(),
        os.path.basename(os.path.normpath(app_dir())),
        _database_scope_token(),
    )
    if _CACHE and _CACHE[0] == key:
        return _CACHE[1]
    claims = _scan_other_profiles()
    _CACHE = (key, claims)
    return claims


def other_owned_ids(kind: str) -> set[int]:
    if kind not in _KINDS:
        return set()
    return set(other_claims().get(kind) or ())


def site_id_is_foreign(kind: str, site_id) -> bool:
    number = _as_int(site_id)
    if not number:
        return False
    return number in other_owned_ids(kind)


def other_variation_site_skus() -> set[str]:
    return set(other_claims().get("variation_skus") or ())


def load_our_variation_map() -> dict:
    from sync_app.core.sync_utils import site_scoped_path

    path = site_scoped_path("variation_woo_map.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def remembered_variation_sku(erp_sku: str) -> str:
    entry = load_our_variation_map().get(str(erp_sku or "").strip())
    if isinstance(entry, dict):
        return str(entry.get("site_sku") or "").strip()
    return ""


_PENDING_VARIATIONS: dict[str, dict] = {}


def queue_variation_link(erp_sku: str, variation_id, site_sku: str) -> None:
    erp = str(erp_sku or "").strip()
    site = str(site_sku or "").strip()
    number = _as_int(variation_id)
    if not erp or not site or not number:
        return
    _PENDING_VARIATIONS[erp] = {"id": number, "site_sku": site}


def drop_variation_links_for_parent(parent_sku: str) -> int:
    """لینک متغیرهای یک کالا را برمی‌دارد. وقتی خود کالا از سایت یا دیتابیس حذف شده."""
    parent = str(parent_sku or "").strip()
    if not parent:
        return 0
    prefix = parent + "-V"
    pending = [key for key in list(_PENDING_VARIATIONS) if key == parent or key.startswith(prefix)]
    for key in pending:
        _PENDING_VARIATIONS.pop(key, None)
    current = load_our_variation_map()
    kept = {
        key: value
        for key, value in current.items()
        if str(key) != parent and not str(key).startswith(prefix)
    }
    removed = len(current) - len(kept)
    if not removed:
        return len(pending)
    from sync_app.core.sync_utils import site_scoped_path

    path = site_scoped_path("variation_woo_map.json")
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(kept, handle, ensure_ascii=False, indent=2)
    except Exception:
        return len(pending)
    return removed + len(pending)


def drop_variation_links_missing_on_site(live_ids_by_parent: dict[str, set[int]]) -> list[str]:
    """اگر متغیر روی سایت نیست، لینک ذخیره‌شده‌اش را برمی‌دارد.

    فقط والدهایی که فهرست متغیرشان از سایت خوانده شده در live_ids_by_parent هستند.
    """
    if not live_ids_by_parent:
        return []
    current = load_our_variation_map()
    kept = {}
    removed: list[str] = []
    for key, value in current.items():
        text = str(key)
        parent = text.split("-V", 1)[0]
        if parent not in live_ids_by_parent:
            kept[key] = value
            continue
        vid = 0
        if isinstance(value, dict):
            try:
                vid = int(value.get("id") or 0)
            except (TypeError, ValueError):
                vid = 0
        if vid and vid in live_ids_by_parent[parent]:
            kept[key] = value
        else:
            removed.append(text)
            _PENDING_VARIATIONS.pop(text, None)
    if removed:
        from sync_app.core.sync_utils import site_scoped_path

        path = site_scoped_path("variation_woo_map.json")
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(kept, handle, ensure_ascii=False, indent=2)
        except Exception:
            return []
    return removed


def drop_variation_links_without_articles(article_codes: set[str]) -> int:
    """لینک متغیری که کالای والدش دیگر در دیتابیس نیست."""
    codes = {str(code).strip() for code in article_codes if str(code).strip()}
    current = load_our_variation_map()
    kept = {}
    for key, value in current.items():
        text = str(key)
        parent = text.split("-V", 1)[0]
        if parent in codes:
            kept[key] = value
    removed = len(current) - len(kept)
    if not removed:
        return 0
    from sync_app.core.sync_utils import site_scoped_path

    path = site_scoped_path("variation_woo_map.json")
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(kept, handle, ensure_ascii=False, indent=2)
    except Exception:
        return 0
    return removed


def flush_variation_links() -> None:
    if not _PENDING_VARIATIONS:
        return
    from sync_app.core.sync_utils import site_scoped_path

    current = load_our_variation_map()
    current.update(_PENDING_VARIATIONS)
    _PENDING_VARIATIONS.clear()
    path = site_scoped_path("variation_woo_map.json")
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(current, handle, ensure_ascii=False, indent=2)
    except Exception:
        pass
