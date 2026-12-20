"""پروفایل کاربر — تنظیمات و فایل‌های داده هر پروفایل در پوشهٔ خودش.

فایل‌های مشترک برنامه (لایسنس و آخرین پروفایل) در shared هستند.
فایل نصب و بروزرسانی سر جایشان می‌مانند چون اسکریپت‌های نصب همان مسیر را می‌خوانند.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading

_current_profile_id: str | None = None

APP_STATE_FILE_NAME = "app_state.json"
PROFILE_CONFIG_NAME = "secure_config.bin"
PROFILE_KEY_NAME = "sync_key.key"

USER_DATA_FILES = (
    "product_woo_map.json",
    "product_woo_map_meta.json",
    "category_map.json",
    "category_images_map.json",
    "product_images_map.json",
    "sku_as_site_variation.json",
    "force_simple_on_site.json",
    "sync.log",
)


_SHARED_FILE_NAMES = (APP_STATE_FILE_NAME, "license.json")
_shared_layout_ready = False


def data_root() -> str:
    local = os.getenv("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(local, "PeechaSync")


def profiles_root() -> str:
    env_path = (os.getenv("PEECHA_PROFILES_DIR") or "").strip()
    if env_path:
        return os.path.normpath(env_path)
    return os.path.join(data_root(), "profiles")


def _folder_has_files(path: str) -> bool:
    if not os.path.isdir(path):
        return False
    for _dirpath, _dirnames, filenames in os.walk(path):
        if filenames:
            return True
    return False


def _migrate_shared_layout() -> None:
    """یک‌بار: لایسنس و وضعیت برنامه به shared، و دادهٔ بدون‌پروفایل به profiles/default.

    اگر مقصد از قبل وجود داشته باشد دست نمی‌خورد تا اطلاعات دو پروفایل قاطی نشود.
    """
    global _shared_layout_ready
    if _shared_layout_ready:
        return
    _shared_layout_ready = True
    root = data_root()
    shared = os.path.join(root, "shared")
    try:
        os.makedirs(shared, exist_ok=True)
    except OSError:
        return
    for name in _SHARED_FILE_NAMES:
        src = os.path.join(root, name)
        dst = os.path.join(shared, name)
        if os.path.isfile(src) and not os.path.exists(dst):
            try:
                shutil.move(src, dst)
            except OSError:
                pass
    if (os.getenv("PEECHA_PROFILES_DIR") or "").strip():
        return
    profiles = os.path.join(root, "profiles")
    old_default = os.path.join(root, "default")
    new_default = os.path.join(profiles, "default")
    if os.path.isdir(old_default) and not _folder_has_files(new_default):
        try:
            os.makedirs(profiles, exist_ok=True)
            if os.path.isdir(new_default):
                shutil.rmtree(new_default)
            shutil.move(old_default, new_default)
        except OSError:
            pass
    old_orders = os.path.join(root, "split_orders")
    if not os.path.isdir(old_orders):
        return
    owner = "default"
    state_path = os.path.join(shared, APP_STATE_FILE_NAME)
    if os.path.isfile(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as handle:
                state = json.load(handle)
            if isinstance(state, dict) and state.get("last_profile"):
                owner = sanitize_profile_id(str(state.get("last_profile")))
        except Exception:
            owner = "default"
    dest_orders = os.path.join(profiles, owner, "split_orders")
    if os.path.exists(dest_orders):
        return
    try:
        os.makedirs(os.path.join(profiles, owner), exist_ok=True)
        shutil.move(old_orders, dest_orders)
    except OSError:
        pass


def shared_dir() -> str:
    _migrate_shared_layout()
    path = os.path.join(data_root(), "shared")
    os.makedirs(path, exist_ok=True)
    return path


def app_state_path() -> str:
    return os.path.join(shared_dir(), APP_STATE_FILE_NAME)


def sanitize_profile_id(username: str) -> str:
    name = (username or "").strip().lower()
    name = re.sub(r"[^\w\-]+", "_", name, flags=re.UNICODE)
    name = name.strip("_")
    return name or "default"


def get_current_profile_id() -> str | None:
    return _current_profile_id


def get_current_profile_display_name() -> str:
    return _current_profile_id or ""


def _real_shop_names() -> list[str]:
    """پوشه‌های واقعی فروشگاه، جدیدترین اول. پوشهٔ default جزو آن‌ها نیست."""
    root = data_root()
    found = []
    try:
        names = os.listdir(root)
    except OSError:
        return []
    for name in names:
        if name in {"default", "shared", "profiles"} or name.startswith(("_", ".")):
            continue
        path = os.path.join(root, name)
        if not os.path.isdir(path):
            continue
        if os.path.isfile(os.path.join(path, "scope.json")) or os.path.isfile(os.path.join(path, PROFILE_CONFIG_NAME)):
            found.append(name)
    found.sort(key=lambda name: os.path.getmtime(os.path.join(root, name)), reverse=True)
    return found


def _existing_shop_folder() -> str:
    """فقط وقتی یک پوشهٔ فروشگاه وجود دارد همان برگردانده می‌شود."""
    found = _real_shop_names()
    if len(found) == 1:
        return found[0]
    return ""


def profile_dir(profile_id: str | None = None) -> str:
    """فقط پوشهٔ خودِ این پروفایل. پروفایل دیگر، یا پوشهٔ مشترک، برنمی‌گردد."""
    pid = sanitize_profile_id(profile_id or _current_profile_id or "default")
    state = load_app_state()
    mapping = state.get("profile_folders") if isinstance(state.get("profile_folders"), dict) else {}
    folder = str(mapping.get(pid) or "").strip()
    if folder in {"", "default", "shared", "profiles", "_profiles"}:
        return ""
    path = os.path.join(data_root(), folder)
    if not os.path.isdir(path):
        return ""
    return path


def profile_staging_dir(profile_id: str | None = None) -> str:
    """تنظیمات پروفایل تا وقتی سایت و دیتابیس هر دو ذخیره نشده‌اند."""
    pid = sanitize_profile_id(profile_id or _current_profile_id or "default")
    return os.path.join(data_root(), "_profiles", pid)


_shop_layout_ready = False
_shop_layout_running = False
_ensuring_shop = False
_provisional_hold = 0
_forced_owner = ""
_SHARED_KEEP_FILES = {
    "license.json",
    "app_state.json",
    "single_instance.log",
    "dev_lock.json",
}
_PROFILE_ASSET_FILES = ("secure_config.bin", "sync_key.key", "sync.log")
_PROFILE_ASSET_DIRS = (
    "product_images",
    "variation_images",
    "category_images",
    "incoming_mobile_photos",
    "mobile_photo_tls",
    "config_backups",
    "split_orders",
)
_ROOT_KEEP_FILES = {
    "install.loc",
    "install-errors.log",
    "install-progress.txt",
    "startup-errors.log",
    "update-pending",
}


def _remember_profile_folder(profile_id: str, folder_name: str) -> None:
    pid = sanitize_profile_id(profile_id)
    folder = str(folder_name or "").strip()
    if not pid or not folder or folder in ("shared", "profiles", "_profiles", "default"):
        return
    state = load_app_state()
    mapping = state.get("profile_folders")
    if not isinstance(mapping, dict):
        mapping = {}
    if (
        mapping.get(pid) == folder
        and state.get("data_folder") == folder
        and state.get("last_profile") == pid
    ):
        return
    mapping[pid] = folder
    state["profile_folders"] = mapping
    state["data_folder"] = folder
    state["last_profile"] = pid
    save_app_state(state)


def _merge_into(src: str, dest: str) -> None:
    """محتوای مبدأ به مقصد می‌رود. اگر همان فایل آنجا باشد، کپی اضافه حذف می‌شود."""
    os.makedirs(dest, exist_ok=True)
    for name in list(os.listdir(src)):
        source = os.path.join(src, name)
        target = os.path.join(dest, name)
        try:
            if os.path.isdir(source):
                if os.path.isdir(target):
                    _merge_into(source, target)
                    if not os.listdir(source):
                        os.rmdir(source)
                elif not os.path.exists(target):
                    shutil.move(source, target)
            elif os.path.isfile(source):
                if os.path.exists(target):
                    os.remove(source)
                else:
                    shutil.move(source, target)
        except OSError:
            continue


def _delete_extra_files(folder: str) -> None:
    if not os.path.isdir(folder):
        return
    for name in list(os.listdir(folder)):
        path = os.path.join(folder, name)
        if name == "single_instance.log" or name.endswith((".pre_site_scope_backup", ".pre_erp_family_scope_backup")):
            try:
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    os.remove(path)
            except OSError:
                pass


def _slug_piece(value: str) -> str:
    text = str(value or "").strip().lower().replace("\\", "-").replace("/", "-")
    text = re.sub(r"[^0-9a-z._-]+", "", text)
    return text.strip("-_.")


def _slug_from_marker_file(marker_path: str, fallback: str) -> str:
    try:
        with open(marker_path, "r", encoding="utf-8") as handle:
            marker = json.load(handle)
        if not isinstance(marker, dict):
            return fallback
        url = str(marker.get("url") or "").strip().lower().rstrip("/")
        for prefix in ("https://", "http://"):
            if url.startswith(prefix):
                url = url[len(prefix):]
                break
        if url.startswith("www."):
            url = url[4:]
        host = url.split("/")[0]
        provider = str(marker.get("erp_provider") or "").strip().lower()
        if provider == "holoo":
            provider = "dejavu"
        token = str(marker.get("database") or "")
        server, database = "", token
        if "|" in token:
            server, database = token.split("|", 1)
        parts = [_slug_piece(host) or _slug_piece(str(marker.get("platform") or "")) or "site", _slug_piece(server), _slug_piece(database)]
        if provider and provider not in ("dejavu", "holoo"):
            parts.append(_slug_piece(provider))
        slug = "__".join(part for part in parts if part)
        return (slug[:80].rstrip("-_.") if slug else "") or fallback
    except Exception:
        return fallback


def migrate_shop_layout() -> None:
    """پوشهٔ پروفایل و sites برداشته می‌شود.

    هر فروشگاه مستقیم داخل PeechaSync قرار می‌گیرد و عکس، تنظیمات و لینک‌ها
    داخل همان پوشه می‌مانند.
    """
    global _shop_layout_ready, _shop_layout_running
    if _shop_layout_ready or _shop_layout_running:
        return
    _shop_layout_running = True
    try:
        _migrate_shop_layout_body()
    finally:
        _shop_layout_running = False
        _shop_layout_ready = True


def _repair_stray_default_folder() -> None:
    """اگر تعویض پروفایل پوشهٔ default ساخته باشد، داده به پوشهٔ فروشگاه برمی‌گردد."""
    root = data_root()
    shop_name = _existing_shop_folder()
    if not shop_name:
        return
    shop = os.path.join(root, shop_name)
    stray = os.path.join(root, "default")
    if os.path.isdir(stray):
        backup_src = os.path.join(stray, "config_backups")
        if os.path.isdir(backup_src):
            _merge_into(backup_src, os.path.join(shop, "config_backups"))
        for name in ("secure_config.bin", "sync_key.key"):
            source = os.path.join(stray, name)
            target = os.path.join(shop, name)
            if not os.path.isfile(source):
                continue
            try:
                if not os.path.isfile(target) or os.path.getmtime(source) >= os.path.getmtime(target):
                    shutil.copy2(source, target)
            except OSError:
                pass
        shutil.rmtree(stray, ignore_errors=True)
    state = load_app_state()
    mapping = state.get("profile_folders")
    if not isinstance(mapping, dict):
        mapping = {}
    changed = False
    for key, value in list(mapping.items()):
        if str(value) == "default":
            mapping[key] = shop_name
            changed = True
    if "default" not in mapping:
        mapping["default"] = shop_name
        changed = True
    if state.get("data_folder") in ("", "default"):
        state["data_folder"] = shop_name
        changed = True
    if changed:
        state["profile_folders"] = mapping
        if not state.get("last_profile"):
            state["last_profile"] = "default"
        save_app_state(state)


def _migrate_shop_layout_body() -> None:
    _apply_pending_folder_rename()
    _collapse_single_profile_duplicate()
    _drop_orphan_placeholders()
    root = data_root()
    profiles = os.path.join(root, "profiles")
    shops: list[tuple[str, str, str]] = []
    if os.path.isdir(profiles):
        for login in os.listdir(profiles):
            login_dir = os.path.join(profiles, login)
            sites = os.path.join(login_dir, "sites")
            if not os.path.isdir(login_dir) or not os.path.isdir(sites):
                continue
            for name in list(os.listdir(sites)):
                src = os.path.join(sites, name)
                if not os.path.isdir(src):
                    continue
                if name.startswith(("_reset_backup", "_pre_restore_backup_")):
                    continue
                if name.startswith("backup_before_adopt"):
                    continue
                marker = os.path.join(src, "scope.json")
                if not os.path.isfile(marker):
                    if re.fullmatch(r"[0-9a-f]{16}", name):
                        shutil.rmtree(src, ignore_errors=True)
                    continue
                slug = _slug_from_marker_file(marker, name)
                shops.append((login, slug, src))

    by_login: dict[str, list[str]] = {}
    for login, slug, src in shops:
        dest = os.path.join(root, slug)
        _merge_into(src, dest)
        try:
            if os.path.isdir(src) and not os.listdir(src):
                os.rmdir(src)
        except OSError:
            pass
        by_login.setdefault(login, [])
        if slug not in by_login[login]:
            by_login[login].append(slug)

    if os.path.isdir(profiles):
        for login, slugs in by_login.items():
            sites = os.path.join(profiles, login, "sites")
            if not os.path.isdir(sites) or not slugs:
                continue
            dest = os.path.join(root, slugs[-1])
            for name in list(os.listdir(sites)):
                src = os.path.join(sites, name)
                if name.startswith("backup_before_adopt") and os.path.isdir(src):
                    _merge_into(src, dest)
                    shutil.rmtree(src, ignore_errors=True)

    for login, slugs in by_login.items():
        login_dir = os.path.join(profiles, login)
        if not os.path.isdir(login_dir):
            continue
        for index, slug in enumerate(slugs):
            dest = os.path.join(root, slug)
            last = index == len(slugs) - 1
            for name in _PROFILE_ASSET_FILES:
                source = os.path.join(login_dir, name)
                target = os.path.join(dest, name)
                if not os.path.isfile(source):
                    continue
                try:
                    if os.path.exists(target):
                        if last:
                            os.remove(source)
                    elif last:
                        shutil.move(source, target)
                    else:
                        shutil.copy2(source, target)
                except OSError:
                    pass
            for name in _PROFILE_ASSET_DIRS:
                source = os.path.join(login_dir, name)
                target = os.path.join(dest, name)
                if not os.path.isdir(source):
                    continue
                try:
                    if last:
                        _merge_into(source, target)
                        if os.path.isdir(source) and not os.listdir(source):
                            os.rmdir(source)
                    elif not os.path.exists(target):
                        shutil.copytree(source, target)
                except OSError:
                    pass
        _delete_extra_files(login_dir)
        sites = os.path.join(login_dir, "sites")
        try:
            if os.path.isdir(sites) and not os.listdir(sites):
                os.rmdir(sites)
        except OSError:
            pass
        try:
            leftover = os.listdir(login_dir)
        except OSError:
            leftover = ["keep"]
        if not leftover or all(name.lower().endswith(".log") or name == "sites" for name in leftover):
            shutil.rmtree(login_dir, ignore_errors=True)

    try:
        if os.path.isdir(profiles) and not os.listdir(profiles):
            os.rmdir(profiles)
    except OSError:
        pass

    old_default = os.path.join(root, "default")
    if os.path.isdir(old_default):
        try:
            names = os.listdir(old_default)
        except OSError:
            names = ["keep"]
        if not names or all(name.lower().endswith(".log") for name in names):
            shutil.rmtree(old_default, ignore_errors=True)

    state = load_app_state()
    mapping = state.get("profile_folders")
    if not isinstance(mapping, dict):
        mapping = {}
    for login, slugs in by_login.items():
        if slugs:
            mapping[sanitize_profile_id(login)] = slugs[-1]
    if mapping:
        active_login = sanitize_profile_id(str(state.get("last_profile") or "")) or next(iter(mapping))
        if active_login not in mapping:
            active_login = next(iter(mapping))
        state["profile_folders"] = mapping
        state["data_folder"] = mapping[active_login]
        state["last_profile"] = active_login
        save_app_state(state)

    active = str(state.get("data_folder") or "")
    if active and active != "default":
        _delete_extra_files(os.path.join(root, active))
    _repair_stray_default_folder()
    _unify_shop_folder_names()
    _drop_placeholder_default()


_PROVIDER_SUFFIXES = ("__dejavu", "__holoo", "__dasht", "__sepidar", "__ghiaas")
_PLATFORM_PREFIXES = ("woocommerce__", "prestashop__", "site__")


def _unify_shop_folder_names() -> None:
    """پوشه‌های یک فروشگاه را به نام سایت__سرور__دیتابیس جمع می‌کند و پوشهٔ اضافی را حذف می‌کند."""
    root = data_root()
    try:
        names = os.listdir(root)
    except OSError:
        return
    for name in list(names):
        path = os.path.join(root, name)
        if not os.path.isdir(path) or name in {"shared", "profiles", "default"}:
            continue
        short = name
        for suffix in _PROVIDER_SUFFIXES:
            if short.endswith(suffix):
                short = short[: -len(suffix)]
                break
        if short == name:
            continue
        dest = os.path.join(root, short)
        if os.path.normpath(dest) == os.path.normpath(path):
            continue
        if not os.path.exists(dest):
            try:
                os.rename(path, dest)
                _rewrite_stored_paths(path, dest)
            except OSError:
                pass
        elif _folder_has_link_data(path):
            continue
        else:
            _merge_into(path, dest)
            shutil.rmtree(path, ignore_errors=True)
    try:
        names = os.listdir(root)
    except OSError:
        return
    for name in list(names):
        path = os.path.join(root, name)
        if not os.path.isdir(path):
            continue
        if not name.startswith(_PLATFORM_PREFIXES):
            continue
        has_data = False
        for filename in ("secure_config.bin", "product_woo_map.json", "scope.json"):
            if os.path.isfile(os.path.join(path, filename)):
                has_data = True
                break
        if not has_data:
            shutil.rmtree(path, ignore_errors=True)
    profiles = os.path.join(root, "profiles")
    if os.path.isdir(profiles):
        shutil.rmtree(profiles, ignore_errors=True)
    state = load_app_state()
    mapping = state.get("profile_folders")
    if not isinstance(mapping, dict):
        return
    changed = False
    for key, value in list(mapping.items()):
        renamed = str(value or "")
        for suffix in _PROVIDER_SUFFIXES:
            if renamed.endswith(suffix):
                renamed = renamed[: -len(suffix)]
                break
        if renamed and renamed != value and os.path.isdir(os.path.join(root, renamed)):
            mapping[key] = renamed
            changed = True
    data_folder = str(state.get("data_folder") or "")
    for suffix in _PROVIDER_SUFFIXES:
        if data_folder.endswith(suffix):
            shorter = data_folder[: -len(suffix)]
            if os.path.isdir(os.path.join(root, shorter)):
                state["data_folder"] = shorter
                changed = True
            break
    if changed:
        state["profile_folders"] = mapping
        save_app_state(state)


def _drop_placeholder_default() -> None:
    """پوشهٔ default را حذف می‌کند و مسیر فعال را به پوشهٔ واقعی فروشگاه برمی‌گرداند."""
    root = data_root()
    real = _real_shop_names()
    state = load_app_state()
    mapping = state.get("profile_folders")
    if not isinstance(mapping, dict):
        mapping = {}
    changed = False
    if real:
        for key, value in list(mapping.items()):
            if str(value) in {"", "default"} or not os.path.isdir(os.path.join(root, str(value))):
                mapping[key] = real[0]
                changed = True
        if str(state.get("data_folder") or "") not in real:
            state["data_folder"] = real[0]
            changed = True
        if not state.get("last_profile"):
            state["last_profile"] = "default"
    if changed:
        state["profile_folders"] = mapping
        save_app_state(state)
    stray = os.path.join(root, "default")
    if not os.path.isdir(stray):
        return
    if os.path.isfile(os.path.join(stray, "scope.json")) or os.path.isfile(os.path.join(stray, "product_woo_map.json")):
        return
    shutil.rmtree(stray, ignore_errors=True)


def ensure_profile_dir(profile_id: str | None = None) -> str:
    if not _shop_layout_running:
        _migrate_shared_layout()
        migrate_shop_layout()
    pid = sanitize_profile_id(profile_id or _current_profile_id or "default")
    path = profile_dir(pid)
    if not path and not _shop_layout_running and not _ensuring_shop:
        try:
            ensure_shop_folder(pid)
        except Exception:
            pass
        path = profile_dir(pid)
    if path:
        os.makedirs(path, exist_ok=True)
        _remember_profile_folder(pid, os.path.basename(path))
        return path
    return ""


def reset_profile_match_data(profile_id: str | None = None) -> dict:
    """لینک کالا، دسته‌بندی و متغیر فقط برای سایت و دیتابیس همین پروفایل.

    پروفایل‌های دیگر، و سایت یا دیتابیس دیگری داخل همین پروفایل، دست نمی‌خورند.
    اتصال و سفارش‌های ثبت‌شده می‌مانند.
    """
    del profile_id
    from sync_app.core.site_link_reset import reset_site_links

    result = reset_site_links()
    try:
        from sync_app.core import sync_utils

        sync_utils._other_db_product_ids = None
        from sync_app.core.site_ownership import clear_ownership_cache

        clear_ownership_cache()
    except Exception:
        pass
    return {
        "removed": len(result.get("moved") or []),
        "profile": get_current_profile_id() or "default",
        "backup_dir": result.get("backup_dir") or "",
    }


def profile_data_path(*parts, profile_id: str | None = None) -> str:
    return os.path.join(ensure_profile_dir(profile_id), *parts)


def shop_folder_name_from_config(cfg: dict | None) -> str:
    """همان نام پوشه: سایت، سرور و دیتابیس."""
    if not isinstance(cfg, dict) or not cfg:
        return ""
    try:
        from sync_app.core.integrations.commerce_provider import store_platform
        from sync_app.core.integrations.erp_provider import normalize_erp_provider_key
        from sync_app.core.sync_utils import (
            _database_scope_token,
            _normalize_scope_url,
            _readable_scope_folder,
        )

        platform = store_platform(cfg)
        url_key = "PS_URL" if platform == "prestashop" else "WC_URL"
        url = _normalize_scope_url(str(cfg.get(url_key) or ""), platform)
        provider = normalize_erp_provider_key(cfg.get("ERP_PROVIDER"))
        if provider == "holoo":
            provider = "dejavu"
        db_token = _database_scope_token(cfg)
        if not url or not db_token:
            return ""
        slug = _readable_scope_folder(platform, url, provider, db_token)
    except Exception:
        return ""
    if not slug or slug in {"site", "default"}:
        return ""
    return slug


def _rewrite_stored_paths(old_dir: str, new_dir: str) -> None:
    """بعد از تغییر نام پوشه، مسیرهای مطلق داخل فایل‌های همان پوشه به نام جدید می‌رسند."""
    old = os.path.normpath(old_dir)
    new = os.path.normpath(new_dir)
    if not old or old == new or not os.path.isdir(new):
        return
    old_fwd = old.replace("\\", "/")
    new_fwd = new.replace("\\", "/")
    for dirpath, _, filenames in os.walk(new):
        for name in filenames:
            if not name.endswith((".json", ".jsonl", ".txt")):
                continue
            path = os.path.join(dirpath, name)
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    text = handle.read()
            except (OSError, UnicodeError):
                continue
            if old not in text and old_fwd not in text:
                continue
            updated = text.replace(old, new).replace(old_fwd, new_fwd)
            try:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(updated)
            except OSError:
                pass


def _retarget_folder_name(old_name: str, new_name: str) -> None:
    state = load_app_state()
    mapping = state.get("profile_folders")
    if isinstance(mapping, dict):
        for key, value in list(mapping.items()):
            if value == old_name:
                mapping[key] = new_name
        state["profile_folders"] = mapping
    if state.get("data_folder") == old_name:
        state["data_folder"] = new_name
    site_map = state.get("site_folders")
    if isinstance(site_map, dict):
        for key, value in list(site_map.items()):
            if value == old_name:
                site_map[key] = new_name
        state["site_folders"] = site_map
    catalog = state.get("preset_catalog")
    if isinstance(catalog, list):
        for item in catalog:
            if isinstance(item, dict) and item.get("folder") == old_name:
                item["folder"] = new_name
        state["preset_catalog"] = catalog
    save_app_state(state)
    try:
        from sync_app.core.site_ownership import clear_ownership_cache

        clear_ownership_cache()
    except Exception:
        pass


def _apply_pending_folder_rename() -> None:
    state = load_app_state()
    pending = state.get("pending_rename")
    if not isinstance(pending, dict):
        return
    old_name = str(pending.get("from") or "").strip()
    new_name = str(pending.get("to") or "").strip()
    if not old_name or not new_name or old_name == new_name:
        return
    src = os.path.join(data_root(), old_name)
    dest = os.path.join(data_root(), new_name)
    if os.path.isdir(src) and not os.path.exists(dest):
        _close_logs_under(src)
        try:
            os.rename(src, dest)
        except OSError:
            return
    if not os.path.isdir(dest):
        return
    _rewrite_stored_paths(src, dest)
    _retarget_folder_name(old_name, new_name)
    state = load_app_state()
    state.pop("pending_rename", None)
    save_app_state(state)


def _close_logs_under(folder: str) -> None:
    """فایل لاگِ باز مانعِ تغییرِ نام پوشه در ویندوز می‌شود."""
    if not folder or not os.path.isdir(folder):
        return
    import logging

    prefix = os.path.normcase(os.path.normpath(folder))
    loggers = [logging.getLogger()]
    for obj in logging.Logger.manager.loggerDict.values():
        if isinstance(obj, logging.Logger):
            loggers.append(obj)
    for logger in loggers:
        for handler in list(logger.handlers):
            base = str(getattr(handler, "baseFilename", "") or "")
            if not base:
                continue
            if not os.path.normcase(os.path.normpath(base)).startswith(prefix):
                continue
            try:
                handler.close()
            except Exception:
                pass
            logger.removeHandler(handler)


def _rename_existing_shop_folder(current: str, slug: str) -> str:
    """پوشهٔ خودِ همین پروفایل به نام جدید سایت و دیتابیس تغییر می‌کند."""
    dest = os.path.join(data_root(), slug)
    if not current or os.path.normpath(current) == os.path.normpath(shared_dir()):
        os.makedirs(dest, exist_ok=True)
        return dest
    if os.path.normpath(current) == os.path.normpath(dest):
        return dest
    if os.path.exists(dest):
        return current
    if not os.path.isdir(current):
        os.makedirs(dest, exist_ok=True)
        return dest
    old_name = os.path.basename(current)
    _close_logs_under(current)
    try:
        os.rename(current, dest)
    except OSError:
        state = load_app_state()
        state["pending_rename"] = {"from": old_name, "to": slug}
        save_app_state(state)
        return current
    _rewrite_stored_paths(current, dest)
    _retarget_folder_name(old_name, slug)
    state = load_app_state()
    state.pop("pending_rename", None)
    save_app_state(state)
    return dest


def _lift_shop_files_from_shared(dest: str) -> None:
    """فایل‌های فروشگاه که اشتباهاً در shared مانده‌اند به پوشهٔ پروفایل می‌روند."""
    if not dest or os.path.normpath(dest) == os.path.normpath(shared_dir()):
        return
    shared = shared_dir()
    try:
        names = os.listdir(shared)
    except OSError:
        return
    os.makedirs(dest, exist_ok=True)
    for name in names:
        if name in _SHARED_KEEP_FILES or name in _ROOT_KEEP_FILES:
            continue
        source = os.path.join(shared, name)
        target = os.path.join(dest, name)
        if os.path.exists(target):
            continue
        try:
            shutil.move(source, target)
        except OSError:
            pass


def _adopt_config_into_shop(cfg: dict | None, dest: str) -> None:
    """اگر تنظیمات بیرون از پوشهٔ فروشگاه ذخیره شده، کنار همان پوشه قرار می‌گیرد."""
    if not isinstance(cfg, dict) or not dest:
        return
    src_cfg = str(cfg.get("_CONFIG_PATH") or "")
    src_key = str(cfg.get("_KEY_PATH") or "")
    if not src_cfg or not os.path.isfile(src_cfg):
        return
    if os.path.normpath(os.path.dirname(src_cfg)) == os.path.normpath(dest):
        return
    target_cfg = os.path.join(dest, PROFILE_CONFIG_NAME)
    target_key = os.path.join(dest, PROFILE_KEY_NAME)
    if os.path.isfile(target_cfg):
        return
    os.makedirs(dest, exist_ok=True)
    if src_key and os.path.isfile(src_key):
        shutil.copy2(src_key, target_key)
    shutil.copy2(src_cfg, target_cfg)
    try:
        os.remove(src_cfg)
        if src_key and os.path.normpath(os.path.dirname(src_key)) == os.path.normpath(os.path.dirname(src_cfg)):
            if os.path.isfile(src_key):
                os.remove(src_key)
    except OSError:
        pass


def _consume_profile_staging(profile_id: str, dest: str) -> None:
    staging = profile_staging_dir(profile_id)
    if not os.path.isdir(staging) or os.path.normpath(staging) == os.path.normpath(dest):
        return
    os.makedirs(dest, exist_ok=True)
    for name in list(os.listdir(staging)):
        source = os.path.join(staging, name)
        target = os.path.join(dest, name)
        if os.path.exists(target):
            continue
        try:
            shutil.move(source, target)
        except OSError:
            pass
    try:
        if not os.listdir(staging):
            os.rmdir(staging)
    except OSError:
        pass


def _shop_directories() -> list[str]:
    root = data_root()
    found = []
    try:
        names = os.listdir(root)
    except OSError:
        return []
    for name in names:
        if name in {"shared", "profiles", "_profiles", "default"} or name.startswith((".", "_")):
            continue
        path = os.path.join(root, name)
        if os.path.isdir(path):
            found.append(path)
    return found


def _read_scope(folder: str) -> dict:
    path = os.path.join(folder, "scope.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_scope(folder: str, data: dict) -> None:
    if not folder:
        return
    os.makedirs(folder, exist_ok=True)
    try:
        with open(os.path.join(folder, "scope.json"), "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _stamp_scope_site(folder: str, site_id: str) -> None:
    site_id = str(site_id or "").strip()
    if not folder or not site_id or not os.path.isdir(folder):
        return
    path = os.path.join(folder, "scope.json")
    data = _read_scope(folder)
    if str(data.get("site_id") or "") == site_id:
        return
    data["site_id"] = site_id
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _active_commerce_site_id(cfg: dict) -> str:
    return str(cfg.get("ACTIVE_WC_SITE_ID") or cfg.get("ACTIVE_PS_SITE_ID") or "").strip()


def _bind_site_folder(site_id: str, folder_name: str) -> None:
    site_id = str(site_id or "").strip()
    folder_name = str(folder_name or "").strip()
    if not site_id or not folder_name:
        return
    state = load_app_state()
    mapping = state.get("site_folders")
    if not isinstance(mapping, dict):
        mapping = {}
    if mapping.get(site_id) == folder_name:
        return
    mapping[site_id] = folder_name
    state["site_folders"] = mapping
    save_app_state(state)


def _folder_owned_by_site(site_id: str) -> str:
    """پوشهٔ این پروفایل، فقط با شناسهٔ خودش. شباهت آدرس یا دیتابیس ملاک نیست."""
    site_id = str(site_id or "").strip()
    if not site_id:
        return ""
    state = load_app_state()
    mapping = state.get("site_folders") if isinstance(state.get("site_folders"), dict) else {}
    name = str(mapping.get(site_id) or "").strip()
    if name:
        path = os.path.join(data_root(), name)
        if os.path.isdir(path):
            return path
    if site_id.startswith("preset:"):
        preset = site_id.split(":", 1)[1]
        for path in _shop_directories():
            if str(_read_scope(path).get("preset_id") or "").strip() == preset:
                return path
        return ""
    for path in _shop_directories():
        if str(_read_scope(path).get("site_id") or "").strip() == site_id:
            return path
    return ""


def _slug_for_new_profile(slug: str, site_id: str, owned: str) -> str:
    """اگر نام الگوریتم را پروفایل دیگری گرفته باشد، این پروفایل پوشهٔ دیگری می‌گیرد."""
    if not slug:
        return ""
    dest = os.path.join(data_root(), slug)
    if not os.path.exists(dest):
        return slug
    if owned and os.path.normpath(owned) == os.path.normpath(dest):
        return slug
    suffix = re.sub(r"[^a-z0-9]", "", str(site_id or "site").lower())[:8] or "site"
    unique = f"{slug}__{suffix}"
    if len(unique) > 80:
        unique = unique[:80].rstrip("-_.")
    return unique


def provisional_name_held() -> bool:
    return _provisional_hold > 0


def hold_provisional_name(owner: str = "") -> None:
    """تا پایان همین ذخیره، پوشهٔ تازه‌ساخته به نام واقعی تغییر نکند."""
    global _provisional_hold, _forced_owner
    _provisional_hold += 1
    owner = str(owner or "").strip()
    if owner:
        _forced_owner = owner


def release_provisional_name() -> None:
    global _provisional_hold, _forced_owner
    if _provisional_hold > 0:
        _provisional_hold -= 1
    if _provisional_hold == 0:
        _forced_owner = ""


def _stamp_owner(folder: str, owner: str) -> None:
    owner = str(owner or "").strip()
    if not folder or not owner or not os.path.isdir(folder):
        return
    data = _read_scope(folder)
    if owner.startswith("preset:"):
        data["preset_id"] = owner.split(":", 1)[1]
    else:
        data["site_id"] = owner
    _write_scope(folder, data)
    _bind_site_folder(owner, os.path.basename(folder))


def claim_folder_owner(folder: str, owner: str) -> None:
    """پوشهٔ فعلی مال همین پروفایل می‌ماند و ذخیرهٔ بعدی آن را برنمی‌دارد."""
    _stamp_owner(folder, owner)


def _is_provisional_folder_name(name: str) -> bool:
    """پوشهٔ موقت، قبل از معلوم شدن سایت و دیتابیس. پوشهٔ فروشگاه نیست."""
    name = str(name or "").strip().lower()
    return (
        name in {"profile", "profiles", "_profiles", "default"}
        or name.startswith("profile__")
        or bool(re.fullmatch(r"profile-\d+", name))
    )


def _real_shop_folder(path: str) -> str:
    if not path or not os.path.isdir(path):
        return ""
    if _is_provisional_folder_name(os.path.basename(path)):
        return ""
    return path


def _copy_folder_name(base: str) -> str:
    root = re.sub(r"-\d+$", "", (base or "").strip() or "profile")
    number = 1
    while number < 100:
        suffix = f"-{number}"
        candidate = f"{root}{suffix}"
        if len(candidate) > 80:
            candidate = (root[: 80 - len(suffix)] + suffix).rstrip("-_.")
        if not os.path.exists(os.path.join(data_root(), candidate)):
            return candidate
        number += 1
    return candidate


def saved_profile_count() -> int:
    return len(preset_catalog())


def _folder_has_link_data(folder: str) -> bool:
    if not folder or not os.path.isdir(folder):
        return False
    return any(os.path.isfile(os.path.join(folder, name)) for name in USER_DATA_FILES if name != "sync.log")


def _collapse_single_profile_duplicate() -> None:
    """پروفایلِ اول نباید هم پوشهٔ موقت داشته باشد هم یک کپی با -1."""
    catalog = preset_catalog()
    if len(catalog) != 1:
        return
    name = str(catalog[0].get("folder") or "").strip()
    preset_id = str(catalog[0].get("id") or "").strip()
    if not preset_id or not re.fullmatch(r"profile__[a-z0-9]+-1", name):
        return
    base = name[:-2]
    root = data_root()
    active = os.path.join(root, name)
    twin = os.path.join(root, base)
    if not os.path.isdir(active) or not os.path.isdir(twin):
        return
    twin_preset = str(_read_scope(twin).get("preset_id") or "").strip()
    if twin_preset and twin_preset != preset_id:
        return
    if _folder_has_link_data(twin):
        return
    site_id = str(_read_scope(twin).get("site_id") or "").strip()
    shutil.rmtree(twin, ignore_errors=True)
    if os.path.isdir(twin):
        return
    try:
        os.rename(active, twin)
    except OSError:
        return
    _retarget_folder_name(name, base)
    scope = _read_scope(twin)
    scope["preset_id"] = preset_id
    scope.pop("name_pending", None)
    if site_id:
        scope["site_id"] = site_id
    _write_scope(twin, scope)
    if site_id:
        _bind_site_folder(site_id, base)
    _bind_site_folder(f"preset:{preset_id}", base)
    remember_preset(preset_id, str(catalog[0].get("title") or ""), base)


def _drop_orphan_placeholders() -> None:
    """profile و profile__شناسه بعد از ساخته شدن پوشهٔ واقعی فروشگاه اضافه هستند."""
    state = load_app_state()
    mapping = state.get("profile_folders") if isinstance(state.get("profile_folders"), dict) else {}
    active_names = {str(value or "").strip() for value in mapping.values()}
    root = data_root()
    try:
        names = os.listdir(root)
    except OSError:
        names = []
    for name in names:
        if name.startswith("_") or not _is_provisional_folder_name(name):
            continue
        if name in active_names:
            continue
        path = os.path.join(root, name)
        if not os.path.isdir(path) or _folder_has_link_data(path):
            continue
        _close_logs_under(path)
        shutil.rmtree(path, ignore_errors=True)
    site_map = state.get("site_folders") if isinstance(state.get("site_folders"), dict) else {}
    changed = False
    for key, value in list(site_map.items()):
        folder = str(value or "").strip()
        if folder and os.path.isdir(os.path.join(root, folder)):
            continue
        site_map.pop(key, None)
        changed = True
    if changed:
        state = load_app_state()
        state["site_folders"] = site_map
        save_app_state(state)
    staging_root = os.path.join(root, "_profiles")
    if not os.path.isdir(staging_root):
        return
    try:
        logins = os.listdir(staging_root)
    except OSError:
        return
    for login in logins:
        shop = _real_shop_folder(profile_dir(login))
        staging = os.path.join(staging_root, login)
        if not shop or not os.path.isdir(staging) or _folder_has_link_data(staging):
            continue
        _close_logs_under(staging)
        shutil.rmtree(staging, ignore_errors=True)
    try:
        if os.path.isdir(staging_root) and not os.listdir(staging_root):
            os.rmdir(staging_root)
    except OSError:
        pass


def create_save_as_folder(profile_id: str | None, owner: str) -> str:
    """کپیِ پوشه ساخته نمی‌شود. پروفایل تازه فقط با دکمهٔ پروفایل جدید ساخته می‌شود."""
    pid = sanitize_profile_id(profile_id or _current_profile_id or "default")
    existing = _folder_owned_by_site(owner) if owner else ""
    if _real_shop_folder(existing):
        _remember_profile_folder(pid, os.path.basename(existing))
        return existing
    return _real_shop_folder(profile_dir(pid))


def _title_folder_name(title: str) -> str:
    text = str(title or "").strip().lower().replace("\\", "-").replace("/", "-").replace(" ", "-")
    cleaned = "".join(ch for ch in text if ch.isalnum() or ch in "-_.")
    return (cleaned.strip("-_.") or "profile")[:40]


def create_blank_profile(title: str, profile_id: str | None = None) -> str:
    """پروفایل خام: فقط نام ذخیره می‌شود. تنظیمات و لینک پروفایل دیگر کپی نمی‌شود."""
    import uuid

    from cryptography.fernet import Fernet

    title = str(title or "").strip()
    pid = sanitize_profile_id(profile_id or _current_profile_id or "default")
    if not title:
        return ""
    for item in preset_catalog():
        if str(item.get("title") or "").strip() != title:
            continue
        folder_name = str(item.get("folder") or "").strip()
        path = os.path.join(data_root(), folder_name) if folder_name else ""
        if path and os.path.isdir(path):
            _remember_profile_folder(pid, folder_name)
            return path
    preset_id = uuid.uuid4().hex[:12]
    owner = f"preset:{preset_id}"
    slug = _title_folder_name(title)
    if os.path.exists(os.path.join(data_root(), slug)):
        slug = _slug_for_new_profile(slug, owner, "")
    dest = os.path.join(data_root(), slug)
    os.makedirs(dest, exist_ok=True)
    key = Fernet.generate_key()
    with open(os.path.join(dest, PROFILE_KEY_NAME), "wb") as handle:
        handle.write(key)
    payload = {"ACTIVE_CONFIG_PRESET_ID": preset_id, "APP_SHOW_LOGIN_SCREEN": True}
    encrypted = Fernet(key).encrypt(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    with open(os.path.join(dest, PROFILE_CONFIG_NAME), "wb") as handle:
        handle.write(encrypted)
    _write_scope(dest, {"preset_id": preset_id, "name_pending": True, "title": title})
    _bind_site_folder(owner, slug)
    remember_preset(preset_id, title, slug)
    _remember_profile_folder(pid, slug)
    return dest


def activate_owner_folder(profile_id: str | None, owner: str) -> str:
    """تعویض پروفایل فقط پوشهٔ از قبل ساخته‌شدهٔ همان پروفایل را فعال می‌کند."""
    path = _folder_owned_by_site(owner)
    preset_id = owner.split(":", 1)[1] if str(owner).startswith("preset:") else ""
    if not path and preset_id:
        for item in preset_catalog():
            if str(item.get("id") or "") != preset_id:
                continue
            folder_name = str(item.get("folder") or "").strip()
            candidate = os.path.join(data_root(), folder_name) if folder_name else ""
            if candidate and os.path.isdir(candidate):
                path = candidate
                break
    if not path:
        return ""
    _remember_profile_folder(profile_id or "default", os.path.basename(path))
    return path


def preset_catalog() -> list[dict]:
    """فهرست پروفایل‌ها از فایل وضعیت و از پوشه‌های موجود. ساختن یکی، بقیه را حذف نمی‌کند."""
    state = load_app_state()
    raw = state.get("preset_catalog")
    by_id: dict[str, dict] = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("id"):
                by_id[str(item.get("id"))] = dict(item)
    root = data_root()
    try:
        names = os.listdir(root)
    except OSError:
        names = []
    for name in names:
        if name in {"shared", "profiles", "_profiles"} or name.startswith((".", "_")):
            continue
        path = os.path.join(root, name)
        if not os.path.isdir(path):
            continue
        scope = _read_scope(path)
        preset_id = str(scope.get("preset_id") or "").strip()
        if not preset_id:
            continue
        title = str(scope.get("title") or "").strip()
        current = by_id.get(preset_id)
        if current is None:
            by_id[preset_id] = {"id": preset_id, "title": title or "بدون عنوان", "folder": name}
            continue
        current["folder"] = name
        if title and str(current.get("title") or "") in {"", "بدون عنوان"}:
            current["title"] = title
    return list(by_id.values())


def remember_preset(preset_id: str, title: str, folder_name: str = "") -> None:
    preset_id = str(preset_id or "").strip()
    if not preset_id:
        return
    state = load_app_state()
    catalog = state.get("preset_catalog")
    if not isinstance(catalog, list):
        catalog = []
    title = (title or "").strip()
    folder_name = str(folder_name or "").strip()
    found = False
    for item in catalog:
        if isinstance(item, dict) and str(item.get("id") or "") == preset_id:
            if title and title != "بدون عنوان":
                item["title"] = title
            elif not str(item.get("title") or "").strip():
                item["title"] = title or "بدون عنوان"
            if folder_name:
                item["folder"] = folder_name
            found = True
            break
    if not found:
        catalog.append({"id": preset_id, "title": title or "بدون عنوان", "folder": folder_name})
    state["preset_catalog"] = catalog
    save_app_state(state)


def delete_profile_storage(preset_id: str) -> None:
    """حذف پروفایل، پوشهٔ خودش را هم از دیسک برمی‌دارد."""
    preset_id = str(preset_id or "").strip()
    if not preset_id:
        return
    state = load_app_state()
    catalog = state.get("preset_catalog")
    if not isinstance(catalog, list):
        catalog = []
    folder_names: set[str] = set()
    kept = []
    for item in catalog:
        if isinstance(item, dict) and str(item.get("id") or "") == preset_id:
            name = str(item.get("folder") or "").strip()
            if name:
                folder_names.add(name)
            continue
        kept.append(item)
    site_map = state.get("site_folders")
    if not isinstance(site_map, dict):
        site_map = {}
    owner_key = f"preset:{preset_id}"
    for key, value in list(site_map.items()):
        if key in {owner_key, preset_id}:
            name = str(value or "").strip()
            if name:
                folder_names.add(name)
            site_map.pop(key, None)
    root = data_root()
    try:
        names = os.listdir(root)
    except OSError:
        names = []
    for name in names:
        path = os.path.join(root, name)
        if not os.path.isdir(path) or name in {"shared", "profiles", "_profiles"}:
            continue
        if str(_read_scope(path).get("preset_id") or "") == preset_id:
            folder_names.add(name)
    protected = {"", "shared", "profiles", "_profiles", "default"}
    for name in list(folder_names):
        if name in protected or not _real_shop_folder(os.path.join(root, name)):
            continue
        path = os.path.join(root, name)
        _close_logs_under(path)
        shutil.rmtree(path, ignore_errors=True)
    mapping = state.get("profile_folders")
    if not isinstance(mapping, dict):
        mapping = {}
    for key, value in list(mapping.items()):
        if str(value or "") in folder_names:
            mapping.pop(key, None)
    if str(state.get("data_folder") or "") in folder_names:
        state["data_folder"] = ""
    state["preset_catalog"] = kept
    state["site_folders"] = site_map
    state["profile_folders"] = mapping
    if not kept:
        staging = os.path.join(root, "_profiles")
        if os.path.isdir(staging):
            _close_logs_under(staging)
            shutil.rmtree(staging, ignore_errors=True)
    save_app_state(state)


def forget_preset(preset_id: str) -> None:
    preset_id = str(preset_id or "").strip()
    state = load_app_state()
    catalog = state.get("preset_catalog")
    if not isinstance(catalog, list):
        return
    state["preset_catalog"] = [
        item for item in catalog
        if not (isinstance(item, dict) and str(item.get("id") or "") == preset_id)
    ]
    save_app_state(state)


def _clear_pending_name(folder: str) -> None:
    if not folder or not os.path.isdir(folder):
        return
    data = _read_scope(folder)
    if not data.get("name_pending"):
        return
    data.pop("name_pending", None)
    _write_scope(folder, data)


def ensure_shop_folder(profile_id: str | None = None, cfg: dict | None = None, *, finalize: bool = False) -> str:
    """پروفایل جدید همیشه پوشهٔ جدید می‌گیرد. فقط پوشهٔ همان شناسه تغییر نام می‌دهد."""
    global _ensuring_shop
    pid = sanitize_profile_id(profile_id or _current_profile_id or "default")
    if _ensuring_shop:
        return profile_dir(pid) or ""
    _ensuring_shop = True
    try:
        if _provisional_hold and _forced_owner:
            owned = _folder_owned_by_site(_forced_owner) or profile_dir(pid)
            if owned:
                _remember_profile_folder(pid, os.path.basename(owned))
                return owned
        current = _real_shop_folder(profile_dir(pid))
        if current:
            # پوشهٔ همین پروفایل می‌ماند. اگر سایت یا دیتابیس خودش عوض شده باشد
            # فقط همین پوشه به نام جدید تغییر می‌کند و پوشهٔ دیگری ساخته نمی‌شود.
            if cfg is None:
                cfg = read_profile_config_readonly(pid) or {}
            slug = shop_folder_name_from_config(cfg) if finalize else ""
            if slug and os.path.basename(current) != slug:
                dest_path = os.path.join(data_root(), slug)
                if not os.path.exists(dest_path):
                    renamed = _rename_existing_shop_folder(current, slug)
                    _clear_pending_name(renamed)
                    _remember_profile_folder(pid, os.path.basename(renamed))
                    return renamed
            _remember_profile_folder(pid, os.path.basename(current))
            return current
        return ""
    finally:
        _ensuring_shop = False


def activate_profile(profile_id: str) -> str:
    """پروفایل فعال را تنظیم می‌کند (بعد از ورود موفق)."""
    global _current_profile_id
    pid = sanitize_profile_id(profile_id)
    _current_profile_id = pid
    ensure_profile_dir(pid)
    try:
        ensure_shop_folder(pid)
    except Exception:
        pass
    try:
        from sync_app.core.sync_utils import reconfigure_app_logging

        reconfigure_app_logging()
    except Exception:
        pass
    return pid


_APP_STATE_CACHE: dict = {}
_APP_STATE_LOCK = threading.Lock()


def load_app_state() -> dict:
    global _APP_STATE_CACHE
    path = app_state_path()
    with _APP_STATE_LOCK:
        if not os.path.exists(path):
            return dict(_APP_STATE_CACHE)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                _APP_STATE_CACHE = data
                return dict(data)
        except Exception:
            pass
        return dict(_APP_STATE_CACHE)


def save_app_state(state: dict) -> None:
    global _APP_STATE_CACHE
    path = app_state_path()
    folder = os.path.dirname(path)
    if not folder:
        return
    payload = dict(state or {})
    with _APP_STATE_LOCK:
        os.makedirs(folder, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _APP_STATE_CACHE = payload


def save_last_profile_id(profile_id: str) -> None:
    state = load_app_state()
    state["last_profile"] = sanitize_profile_id(profile_id)
    save_app_state(state)


def load_last_profile_id() -> str:
    state = load_app_state()
    return sanitize_profile_id(str(state.get("last_profile") or "")) if state.get("last_profile") else ""


def list_profile_ids() -> list[str]:
    migrate_shop_layout()
    state = load_app_state()
    ids: set[str] = set()
    mapping = state.get("profile_folders")
    if isinstance(mapping, dict):
        ids.update(sanitize_profile_id(str(name)) for name in mapping if str(name).strip())
    last = str(state.get("last_profile") or "").strip()
    if last:
        ids.add(sanitize_profile_id(last))
    staging_root = os.path.join(data_root(), "_profiles")
    if os.path.isdir(staging_root):
        for name in os.listdir(staging_root):
            if os.path.isdir(os.path.join(staging_root, name)):
                ids.add(sanitize_profile_id(name))
    if ids:
        return sorted(ids)
    root = profiles_root()
    if not os.path.isdir(root):
        return []
    for name in os.listdir(root):
        path = os.path.join(root, name)
        if os.path.isdir(path):
            ids.add(name)
    return sorted(ids)


def _legacy_base_paths() -> list[str]:
    paths: list[str] = []
    env_path = (os.getenv("PEECHA_CONFIG_DIR") or "").strip()
    if env_path:
        paths.append(env_path)
    if getattr(sys, "frozen", False):
        paths.append(os.path.dirname(sys.executable))
    paths.append(os.path.dirname(os.path.abspath(__file__)))
    paths.append(os.getcwd())
    unique: list[str] = []
    seen = set()
    for p in paths:
        np = os.path.normpath(p)
        if np not in seen:
            seen.add(np)
            unique.append(np)
    return unique


def _legacy_writable_dirs() -> list[str]:
    dirs = _legacy_base_paths()
    if getattr(sys, "frozen", False):
        dirs.insert(0, os.path.dirname(sys.executable))
    else:
        dirs.insert(0, os.getcwd())
    unique: list[str] = []
    seen = set()
    for d in dirs:
        nd = os.path.normpath(d)
        if nd not in seen:
            seen.add(nd)
            unique.append(nd)
    return unique


def _copy_if_exists(src: str, dest: str) -> bool:
    if not src or not os.path.exists(src):
        return False
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.isdir(src):
        if os.path.exists(dest):
            return False
        shutil.copytree(src, dest)
        return True
    if os.path.exists(dest):
        return False
    shutil.copy2(src, dest)
    return True


def migrate_legacy_profiles(log=None) -> str | None:
    """
    اولین اجرا: تنظیمات و mapهای قدیمی را به پروفایل کاربر قبلی منتقل می‌کند.
    """
    if list_profile_ids():
        return load_last_profile_id() or None

    legacy_config_path = None
    legacy_key_path = None
    legacy_username = "default"

    for base in _legacy_base_paths():
        config_file = os.path.join(base, PROFILE_CONFIG_NAME)
        key_file = os.path.join(base, PROFILE_KEY_NAME)
        if not os.path.exists(config_file):
            continue
        legacy_config_path = config_file
        legacy_key_path = key_file if os.path.exists(key_file) else None
        try:
            from sync_app.core.secure_config_loader import load_secure_config

            old_cfg = load_secure_config(log)
            if old_cfg:
                legacy_username = sanitize_profile_id(
                    str(old_cfg.get("APP_LOGIN_USERNAME") or "default")
                )
        except Exception:
            pass
        break

    if not legacy_config_path:
        return None

    profile_id = legacy_username or "default"
    dest = ensure_profile_dir(profile_id)

    _copy_if_exists(legacy_config_path, os.path.join(dest, PROFILE_CONFIG_NAME))
    if legacy_key_path:
        _copy_if_exists(legacy_key_path, os.path.join(dest, PROFILE_KEY_NAME))

    for legacy_dir in _legacy_writable_dirs():
        for filename in USER_DATA_FILES:
            _copy_if_exists(
                os.path.join(legacy_dir, filename),
                os.path.join(dest, filename),
            )

    save_last_profile_id(profile_id)
    if log:
        log.info(f"📁 پروفایل کاربر «{profile_id}» از تنظیمات قبلی ساخته شد.")
    return profile_id


def initialize_new_profile_config(username: str, password: str) -> dict:
    """تنظیمات اولیه برای کاربر تازه."""
    user = (username or "").strip() or "admin"
    cfg = {
        "APP_LOGIN_USERNAME": user,
        "APP_LOGIN_PASSWORD": password or "123456",
        "APP_SHOW_LOGIN_SCREEN": True,
        "APP_THEME": "navy",
        "APP_FONT_SIZE": 14,
    }
    from sync_app.core.secure_config_loader import save_secure_config

    save_secure_config(cfg)
    return load_secure_config_after_profile(log=None) or cfg


def read_profile_config_readonly(profile_id: str) -> dict:
    """کانفیگِ یه پروفایلِ مشخص رو می‌خونه، بدونِ اینکه اون رو پروفایلِ فعال
    کنه — برایِ پیش‌نمایشِ پیش‌تنظیم‌ها تویِ فرمِ لاگین، قبل از اینکه کاربر
    واقعاً وارد بشه (رمز عبور هنوز چک نشده)."""
    from cryptography.fernet import Fernet

    pid = sanitize_profile_id(profile_id)
    base = profile_dir(pid)
    if not base or not os.path.isdir(base):
        return {}
    key_path = os.path.join(base, PROFILE_KEY_NAME)
    config_path = os.path.join(base, PROFILE_CONFIG_NAME)
    if not (os.path.isfile(key_path) and os.path.isfile(config_path)):
        return {}
    try:
        with open(key_path, "rb") as f:
            key = f.read()
        with open(config_path, "rb") as f:
            encrypted = f.read()
        decrypted = Fernet(key).decrypt(encrypted)
        cfg = json.loads(decrypted.decode("utf-8"))
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def _shop_family_name(folder_name: str) -> str:
    parts = [part for part in str(folder_name or "").split("__") if part]
    if len(parts) >= 3:
        return "__".join(parts[:3])
    return str(folder_name or "")


def absorb_missing_presets(cfg: dict) -> dict:
    """اگر فهرست پروفایل‌ها از فایل فعال افتاده باشد، از پوشهٔ همان فروشگاه برمی‌گردد."""
    import copy

    from sync_app.core.config_presets import list_presets
    from sync_app.core.secure_config_loader import _read_encrypted_config

    data = dict(cfg or {})
    if list_presets(data):
        return data
    current = profile_dir(get_current_profile_id() or "default")
    current_name = os.path.basename(current) if current else ""
    family = _shop_family_name(current_name)
    best: list = []
    best_active = ""
    if not family:
        return data
    root = data_root()
    try:
        names = os.listdir(root)
    except OSError:
        return data
    for name in names:
        if name == current_name or _shop_family_name(name) != family:
            continue
        folder = os.path.join(root, name)
        other = _read_encrypted_config(
            os.path.join(folder, PROFILE_CONFIG_NAME),
            os.path.join(folder, PROFILE_KEY_NAME),
        )
        presets = list_presets(other)
        if len(presets) > len(best):
            best = presets
            best_active = str(other.get("ACTIVE_CONFIG_PRESET_ID") or "")
    if not best:
        return data
    restored = copy.deepcopy(best)
    live_label = ""
    sites = data.get("WC_SITES")
    if isinstance(sites, list) and sites and isinstance(sites[0], dict):
        live_label = str(sites[0].get("label") or "").strip()
    store_keys = (
        "WC_URL",
        "WC_CONSUMER_KEY",
        "WC_CONSUMER_SECRET",
        "WP_USERNAME",
        "WP_APP_PASSWORD",
        "WC_TIMEOUT",
        "WC_SITES",
        "ACTIVE_WC_SITE_ID",
    )
    if live_label and str(data.get("WC_URL") or "").strip():
        for item in restored:
            if str(item.get("title") or "").strip() != live_label:
                continue
            snapshot = item.get("snapshot")
            if not isinstance(snapshot, dict):
                continue
            if str(snapshot.get("WC_URL") or "").strip():
                continue
            for key in store_keys:
                if key == "WC_SITES":
                    current_sites = snapshot.get("WC_SITES")
                    current_url = ""
                    if isinstance(current_sites, list) and current_sites and isinstance(current_sites[0], dict):
                        current_url = str(current_sites[0].get("url") or "")
                    if not current_url.strip() and data.get("WC_SITES"):
                        snapshot["WC_SITES"] = copy.deepcopy(data.get("WC_SITES"))
                    continue
                if not snapshot.get(key) and data.get(key) not in (None, ""):
                    snapshot[key] = copy.deepcopy(data.get(key))
    data["CONFIG_PRESETS"] = restored
    if not str(data.get("ACTIVE_CONFIG_PRESET_ID") or "").strip():
        match = next((item for item in restored if str(item.get("title") or "").strip() == live_label), None)
        data["ACTIVE_CONFIG_PRESET_ID"] = str((match or {}).get("id") or best_active or "")
    for item in restored:
        preset_id = str(item.get("id") or "")
        title = str(item.get("title") or "")
        folder_name = current_name
        owned = _folder_owned_by_site(f"preset:{preset_id}") if preset_id else ""
        if owned:
            folder_name = os.path.basename(owned)
        remember_preset(preset_id, title, folder_name)
    if current and not str(_read_scope(current).get("preset_id") or "").strip():
        chosen = str(data.get("ACTIVE_CONFIG_PRESET_ID") or "").strip()
        if chosen:
            scope = _read_scope(current)
            scope["preset_id"] = chosen
            _write_scope(current, scope)
            _bind_site_folder(f"preset:{chosen}", current_name)
    return data


def _write_config_in_place(cfg: dict) -> None:
    """همان فایل تنظیمات پوشهٔ فعال را می‌نویسد و پوشه را عوض نمی‌کند."""
    import json

    from cryptography.fernet import Fernet

    folder = profile_dir(get_current_profile_id() or "default")
    if not folder:
        return
    key_path = os.path.join(folder, PROFILE_KEY_NAME)
    config_path = os.path.join(folder, PROFILE_CONFIG_NAME)
    if not os.path.isfile(key_path):
        return
    data = {key: value for key, value in dict(cfg or {}).items() if key not in {"_CONFIG_PATH", "_KEY_PATH"}}
    with open(key_path, "rb") as handle:
        key = handle.read()
    encrypted = Fernet(key).encrypt(json.dumps(data, indent=4, ensure_ascii=False).encode("utf-8"))
    with open(config_path, "wb") as handle:
        handle.write(encrypted)


def load_secure_config_after_profile(log=None):
    from sync_app.core.secure_config_loader import load_secure_config
    from sync_app.core.wc_site_profiles import ensure_wc_sites
    from sync_app.core.ps_site_profiles import ensure_ps_sites
    cfg = load_secure_config(log) or {}
    if cfg:
        cfg = ensure_wc_sites(cfg)
        cfg = ensure_ps_sites(cfg)
        return cfg
    return cfg
