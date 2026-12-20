# مسیرها، لاگ، چک SQL/Woo
import io
import logging
import logging.handlers
import pyodbc
import requests
import os
import re
import sys
from typing import Iterable

def get_base_path():
    """ مسیر exe یا پروژه """
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def resource_path(*parts):
    """ فایل read-only: فونت، qss، bin """
    base = getattr(sys, '_MEIPASS', get_base_path())
    return os.path.join(base, *parts)


def brand_icon_file() -> str:
    """مسیر آیکن رسمی برند — ICO روی ویندوز برای taskbar."""
    from sync_app.core.brand_assets import brand_icon_path

    return brand_icon_path()


def resolve_runnable_script(base_dir, script_name):
    """مسیر اجرای اسکript — در بسته portable فقط .pyc تحویل می‌شود."""
    if script_name.endswith(".py"):
        pyc_name = script_name[:-3] + ".pyc"
        pyc_path = os.path.join(base_dir, pyc_name)
        if os.path.isfile(pyc_path):
            return pyc_path
    return os.path.join(base_dir, script_name)

def app_dir():
    """پوشه دادهٔ قابل‌نوشتن — per-profile یا AppData (هرگز Program Files)."""
    try:
        from sync_app.core.user_profile import get_current_profile_id, ensure_profile_dir

        pid = get_current_profile_id()
        if pid:
            return ensure_profile_dir(pid)
    except Exception:
        pass

    from sync_app.core.user_profile import ensure_profile_dir

    return ensure_profile_dir("default")


def app_path(*parts):
    """ فایل writable: log, json """
    return os.path.join(app_dir(), *parts)


def _database_scope_token(cfg=None) -> str:
    """شناسهٔ پایدار دیتابیس: سرور + نام دیتابیس.

    مسیر فایل MDF داخل شناسه نیست تا جابه‌جایی همان دیتابیس لینک‌ها را
    دور نیندازد. master هم نادیده گرفته می‌شود چون فقط برای Attach است.
    """
    if cfg is None:
        try:
            from sync_app.core.secure_config_loader import load_secure_config

            cfg = load_secure_config(None) or {}
        except Exception:
            cfg = {}
    server = str((cfg or {}).get("SQL_SERVER") or "").strip().lower().replace(" ", "")
    database = str((cfg or {}).get("SQL_DATABASE") or "").strip().lower()
    if database == "master":
        database = ""
    if not server and not database:
        return ""
    return f"{server}|{database}"


def _site_scope_hash(
    *,
    include_family: bool = True,
    include_database: bool = True,
    include_provider: bool = True,
    provider_override: str | None = None,
) -> str:
    """شناسه‌ی یکتا برایِ «کدوم سایت/پلتفرمِ فروشگاهی + کدوم خانواده‌یِ
    ERP الان فعاله» (پلتفرم + آدرسِ سایت + خانواده‌یِ schemaیِ ERP). برایِ
    namespace کردنِ فایل‌هایِ وضعیتِ سینک (نگاشتِ SKU↔ID، نگاشتِ
    دسته‌بندی و مانندِ آن) که وگرنه: (۱) وقتی یک پروفایل چند سایت/پلتفرمِ
    مختلف داره (چند پریست یا چند WC_SITES/PS_SITES)، بینِ اونا به‌اشتباه
    به اشتراک گذاشته می‌شن؛ (۲) وقتی همون یک سایت رو یک‌بار با یک ERP
    (مثلاً دژاوو) و بعداً با ERPِ دیگه‌ای با schemaیِ متفاوت (مثلاً سپیدار)
    سینک می‌کنن، کدِ کالایِ یک ERP به‌اشتباه به‌عنوانِ کدِ کالایِ ERPِ
    دیگه خونده می‌شه (چون فقط رشته‌کد یکسانه، نه معنا). `include_family`
    فقط برایِ محاسبه‌یِ مسیرِ legacy (پیش از افزودنِ خانواده‌یِ ERP به این
    شناسه) در مهاجرتِ site_scoped_path استفاده می‌شه."""
    try:
        from sync_app.core.secure_config_loader import load_secure_config
        from sync_app.core.integrations.commerce_provider import store_platform

        cfg = load_secure_config(None) or {}
        platform = store_platform(cfg)
        url_key = "PS_URL" if platform == "prestashop" else "WC_URL"
        raw_url = str(cfg.get(url_key) or "")
        url = _normalize_scope_url(raw_url, platform)
        raw = f"{platform}:{url}" if url else platform
        if include_family:
            from sync_app.core.integrations.erp_provider import erp_schema_family

            raw = f"{raw}:{erp_schema_family(cfg)}"
        if include_provider:
            from sync_app.core.integrations.erp_provider import normalize_erp_provider_key

            provider = provider_override or normalize_erp_provider_key(cfg.get("ERP_PROVIDER"))
            # هلو و دژاوو یک جدول کالا دارند؛ لینک‌ها برای همان سایت و دیتابیس یکی است.
            if not provider_override and provider == "holoo":
                provider = "dejavu"
            raw = f"{raw}:{provider}"
        if include_database:
            db_token = _database_scope_token(cfg)
            if db_token:
                raw = f"{raw}:{db_token}"
    except Exception:
        raw = "default"

    import hashlib

    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _slug_piece(text: str) -> str:
    cleaned = str(text or "").strip().lower().replace("\\", "-").replace("/", "-")
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-._")
    return cleaned


def _readable_scope_folder(platform: str, url: str, provider: str, db_token: str) -> str:
    """نام پوشه همیشه سایت، سرور و دیتابیس است.

    نام نرم‌افزار و نام پلتفرم داخل نام پوشه نمی‌آید.
    """
    del platform, provider
    host = _slug_piece(url)
    if not host or host in {"woocommerce", "prestashop", "site"}:
        return ""
    server, database = "", ""
    token = str(db_token or "")
    if "|" in token:
        server, database = token.split("|", 1)
    else:
        database = token
    parts = [host, _slug_piece(server), _slug_piece(database)]
    slug = "__".join(part for part in parts if part)
    if len(slug) > 80:
        slug = slug[:80].rstrip("-_.")
    return slug


def _site_scope_key(
    *,
    include_family: bool = True,
    include_database: bool = True,
    include_provider: bool = True,
    provider_override: str | None = None,
) -> str:
    """نام خوانای پوشهٔ لینکِ سایت و دیتابیس فعلی."""
    try:
        from sync_app.core.secure_config_loader import load_secure_config
        from sync_app.core.integrations.commerce_provider import store_platform
        from sync_app.core.integrations.erp_provider import normalize_erp_provider_key

        cfg = load_secure_config(None) or {}
        platform = store_platform(cfg)
        url_key = "PS_URL" if platform == "prestashop" else "WC_URL"
        url = _normalize_scope_url(str(cfg.get(url_key) or ""), platform)
        provider = provider_override or normalize_erp_provider_key(cfg.get("ERP_PROVIDER"))
        if not provider_override and provider == "holoo":
            provider = "dejavu"
        if not include_provider:
            provider = "dejavu" if provider in ("dejavu", "holoo") else provider
        db_token = _database_scope_token(cfg) if include_database else ""
        if not include_family and not include_database and not include_provider:
            provider = ""
            db_token = ""
        slug = _readable_scope_folder(platform, url, provider, db_token)
        if slug:
            return slug
    except Exception:
        pass
    return _only_readable_site_folder() or "site"


def _only_readable_site_folder() -> str:
    """اگر تنظیمات لحظه‌ای خوانده نشود، فقط وقتی یک پوشهٔ خوانا وجود دارد همان استفاده می‌شود.

    پوشهٔ هش دیگر مسیر نوشتن نیست.
    """
    sites = os.path.join(app_dir(), "sites")
    if not os.path.isdir(sites):
        return ""
    found = []
    for name in os.listdir(sites):
        if name.startswith("backup_before_adopt") or name.startswith("_reset_backup"):
            continue
        if _HASH_DIR_NAME.match(name):
            continue
        if os.path.isfile(os.path.join(sites, name, "scope.json")):
            found.append(name)
    if len(found) == 1:
        return found[0]
    return ""


def _folder_name_from_scope_marker(marker: dict) -> str:
    platform = str(marker.get("platform") or "")
    url = _normalize_scope_url(str(marker.get("url") or ""), platform)
    provider = str(marker.get("erp_provider") or "").strip().lower()
    if provider == "holoo":
        provider = "dejavu"
    return _readable_scope_folder(platform, url, provider, str(marker.get("database") or ""))


def _migrate_pre_database_scope_dir() -> None:
    """پوشهٔ لینکِ قبلی (بدون شناسهٔ دیتابیس) یک‌بار به پوشهٔ دیتابیسِ
    فعلی منتقل می‌شود. دیتابیسِ بعدی پوشهٔ خالی می‌گیرد."""
    if not _database_scope_token():
        return
    new_key = _site_scope_hash(include_provider=False)
    old_key = _site_scope_hash(include_database=False, include_provider=False)
    if new_key == old_key:
        return
    new_dir = os.path.join(app_dir(), "sites", new_key)
    old_dir = os.path.join(app_dir(), "sites", old_key)
    if os.path.isdir(new_dir) or not os.path.isdir(old_dir):
        return
    try:
        os.rename(old_dir, new_dir)
    except OSError:
        pass


def _migrate_pre_provider_scope_dir() -> None:
    """دژاوو، هلو، دشت و سپیدار پوشهٔ لینک جدا دارند.

    پوشهٔ قبلیِ خانواده (دژاوو/هلو با هم، دشت/سپیدار با هم) یک‌بار به
    نرم‌افزارِ الان منتقل می‌شود. نرم‌افزارِ بعدی پوشهٔ خالی می‌گیرد.
    """
    new_key = _site_scope_hash()
    old_key = _site_scope_hash(include_provider=False)
    if new_key == old_key:
        return
    new_dir = os.path.join(app_dir(), "sites", new_key)
    old_dir = os.path.join(app_dir(), "sites", old_key)
    if os.path.isdir(new_dir) or not os.path.isdir(old_dir):
        return
    try:
        os.rename(old_dir, new_dir)
    except OSError:
        pass


def _normalize_scope_url(raw_url: str, platform: str) -> str:
    """نرمال‌سازیِ آدرسِ سایت برایِ محاسبه‌یِ scope key — قبلاً فقط
    lower/rstrip('/')/حذفِ scheme انجام می‌شد؛ یعنی همون سایت با
    «www.» یا پسوندِ «/wp-json/wc/v3» (که برایِ خودِ اتصالِ API بی‌اثره،
    چون wc_api_helper.normalize_wc_store_url جداگانه حذفش می‌کنه) یک
    scope keyِ متفاوت می‌ساخت — یعنی همون سایت، بعدِ ویرایشِ جزئیِ آدرس
    در تنظیمات، یک پوشه‌یِ کاملاً خالی و بی‌ربط می‌گرفت و همه‌یِ
    لینک‌های قبلی گم به‌نظر می‌رسیدن (در حالی که فقط در پوشه‌یِ قبلی
    جا مونده بودن). حالا هم www./wp-json حذف می‌شن تا نوشتارهایِ
    مختلفِ یک آدرسِ یکسان به یک scope key برسن."""
    url = str(raw_url or "").strip().lower().rstrip("/")
    if platform != "prestashop" and url:
        from sync_app.core.wc_api_helper import normalize_wc_store_url

        url = normalize_wc_store_url(url).lower().rstrip("/")
    for prefix in ("https://", "http://"):
        if url.startswith(prefix):
            url = url[len(prefix):]
            break
    if url.startswith("www."):
        url = url[4:]
    return url


def _legacy_unnormalized_site_scope_key(*, include_family: bool = True) -> str:
    """محاسبه‌یِ scope keyِ دقیقاً مثلِ قبل از افزودنِ نرمال‌سازیِ
    www./wp-json — فقط برایِ مهاجرتِ یک‌باره در site_scoped_path (پایین)
    استفاده می‌شه، تا اگه آدرسِ ذخیره‌شده‌یِ کاربر از قبل شاملِ www./
    wp-json بوده (و دیتایِ واقعی‌اش زیرِ اون hashِ قدیمی نشسته)، همون
    دیتا خودکار پیدا و منتقل بشه — بدونِ این تابع، نرمال‌سازیِ بالا برایِ
    این کاربرهایِ خاص باعثِ گم‌شدنِ دوباره‌یِ لینک‌ها می‌شد."""
    try:
        from sync_app.core.secure_config_loader import load_secure_config
        from sync_app.core.integrations.commerce_provider import store_platform

        cfg = load_secure_config(None) or {}
        platform = store_platform(cfg)
        url_key = "PS_URL" if platform == "prestashop" else "WC_URL"
        url = str(cfg.get(url_key) or "").strip().lower().rstrip("/")
        for prefix in ("https://", "http://"):
            if url.startswith(prefix):
                url = url[len(prefix):]
                break
        raw = f"{platform}:{url}" if url else platform
        if include_family:
            from sync_app.core.integrations.erp_provider import erp_schema_family

            raw = f"{raw}:{erp_schema_family(cfg)}"
    except Exception:
        raw = "default"

    import hashlib

    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _migrate_holoo_alias_dir() -> None:
    """پوشهٔ لینکِ جداگانه‌ای که قبلاً فقط برای هلو ساخته شده بود به پوشهٔ
    مشترکِ دژاوو/هلوِ همان سایت و دیتابیس برمی‌گردد. فایلِ موجود بازنویسی نمی‌شود."""
    try:
        from sync_app.core.secure_config_loader import load_secure_config
        from sync_app.core.integrations.erp_provider import normalize_erp_provider_key

        cfg = load_secure_config(None) or {}
        provider = normalize_erp_provider_key(cfg.get("ERP_PROVIDER"))
    except Exception:
        return
    if provider not in ("dejavu", "holoo"):
        return
    current_key = _site_scope_hash()
    alias_key = _site_scope_hash(provider_override="holoo")
    if current_key == alias_key:
        return
    current_dir = os.path.join(app_dir(), "sites", current_key)
    alias_dir = os.path.join(app_dir(), "sites", alias_key)
    if not os.path.isdir(alias_dir):
        return
    if not os.path.isdir(current_dir):
        try:
            os.rename(alias_dir, current_dir)
        except OSError:
            pass
        return
    try:
        import shutil

        for name in os.listdir(alias_dir):
            src = os.path.join(alias_dir, name)
            dst = os.path.join(current_dir, name)
            if os.path.isfile(src) and not os.path.exists(dst):
                shutil.move(src, dst)
    except OSError:
        pass


_MIGRATED_PROFILE_DIRS: set[str] = set()
_HASH_DIR_NAME = re.compile(r"^[0-9a-f]{16}$")


def _cleanup_obsolete_data_folders() -> None:
    """پوشهٔ default قدیمیِ ریشه اگر فقط لاگ باشد، و کپی‌های قبل از تفکیک سایت، حذف می‌شوند.

    بکاپِ ریست و backup_before_adopt حذف نمی‌شوند.
    """
    profile = app_dir()
    try:
        for name in os.listdir(profile):
            if name.endswith(".pre_site_scope_backup") or name.endswith(".pre_erp_family_scope_backup"):
                try:
                    os.remove(os.path.join(profile, name))
                except OSError:
                    pass
    except OSError:
        pass
    try:
        from sync_app.core.user_profile import data_root

        old_default = os.path.join(data_root(), "default")
        if not os.path.isdir(old_default):
            return
        for _dirpath, _dirnames, filenames in os.walk(old_default):
            if any(not str(fn).lower().endswith(".log") for fn in filenames):
                return
        import shutil

        shutil.rmtree(old_default, ignore_errors=True)
    except Exception:
        pass


def _migrate_readable_site_folders() -> None:
    """پوشهٔ هشِ هر سایت را به نام سایت، سرور و دیتابیس عوض می‌کند.

    پوشهٔ هشِ بدون scope.json حذف می‌شود. اگر نام جدید از قبل داده داشته باشد،
    روی آن نوشته نمی‌شود.
    """
    profile = os.path.normpath(app_dir())
    if profile in _MIGRATED_PROFILE_DIRS:
        return
    sites = os.path.join(profile, "sites")
    os.makedirs(sites, exist_ok=True)
    import json
    import shutil

    for name in list(os.listdir(sites)):
        src = os.path.join(sites, name)
        if not os.path.isdir(src):
            continue
        if name.startswith("backup_before_adopt") or name.startswith("_reset_backup"):
            continue
        marker_path = os.path.join(src, "scope.json")
        if not os.path.isfile(marker_path):
            if _HASH_DIR_NAME.match(name):
                shutil.rmtree(src, ignore_errors=True)
            continue
        try:
            with open(marker_path, "r", encoding="utf-8") as handle:
                marker = json.load(handle)
        except Exception:
            continue
        if not isinstance(marker, dict):
            continue
        slug = _folder_name_from_scope_marker(marker)
        if not slug or slug == name:
            continue
        dest = os.path.join(sites, slug)
        if not os.path.exists(dest):
            try:
                os.rename(src, dest)
            except OSError:
                pass
            continue
        for child in list(os.listdir(src)):
            child_src = os.path.join(src, child)
            child_dest = os.path.join(dest, child)
            if os.path.exists(child_dest):
                continue
            try:
                shutil.move(child_src, child_dest)
            except OSError:
                pass
        try:
            if not any(os.scandir(src)):
                os.rmdir(src)
        except OSError:
            pass
    _adopt_flat_site_files()
    _cleanup_obsolete_data_folders()
    _MIGRATED_PROFILE_DIRS.add(profile)


_PROFILE_ROOT_KEEP = {
    "secure_config.bin",
    "sync_key.key",
    "sync.log",
    "single_instance.log",
}


def _adopt_flat_site_files() -> None:
    """فایل لینکِ قدیمیِ کنار تنظیمات، یک‌بار به پوشهٔ خوانای سایت فعلی می‌رود.

    بعد از این، خواندن و نوشتنِ لینک فقط همان پوشه است.
    """
    try:
        dest_name = _site_scope_key()
    except Exception:
        return
    if not dest_name or _HASH_DIR_NAME.match(dest_name):
        return
    dest = os.path.join(app_dir(), "sites", dest_name)
    if not os.path.isdir(dest):
        return
    profile = app_dir()
    for name in list(os.listdir(profile)):
        if name in _PROFILE_ROOT_KEEP or name.lower().endswith(".log"):
            continue
        if name.endswith(".pre_site_scope_backup") or name.endswith(".pre_erp_family_scope_backup"):
            continue
        if not name.endswith((".json", ".jsonl", ".platform", ".flag")):
            continue
        src = os.path.join(profile, name)
        if not os.path.isfile(src):
            continue
        target = os.path.join(dest, name)
        if os.path.exists(target):
            continue
        try:
            import shutil

            shutil.move(src, target)
        except OSError:
            pass


def site_scoped_path(*parts):
    """لینک، سفارش و نگاشت داخل همان پوشهٔ فروشگاه ذخیره می‌شود."""
    base = app_dir()
    if not base:
        raise OSError("پوشه پروفایل پیدا نشد")
    os.makedirs(base, exist_ok=True)
    target = os.path.join(base, *parts)
    _ensure_site_scope_marker(base)
    return target


def _ensure_site_scope_marker(scope_dir: str) -> None:
    """یک فایلِ scope.json سبک کنارِ فایل‌هایِ سایت می‌نویسه (فقط یک‌بار،
    نه در هر فراخوانی) — پلتفرم/آدرس/خانواده‌یِ ERPِ صاحبِ این پوشه رو
    ثبت می‌کنه. هدف: اگه بعداً scope keyِ فعلی به هر دلیلی عوض بشه (مثلِ
    باگِ گزارش‌شده)، بشه از رویِ همین مارکر پوشه‌هایِ قدیمی رو در تبِ
    تنظیمات پیدا و بازیابی کرد — بدونِ این مارکر، پوشه فقط یک hashِ
    بی‌معنیه و هیچ‌جا ثبت نشده کدوم سایت/ERP بوده."""
    marker_path = os.path.join(scope_dir, "scope.json")
    try:
        import json
        import time

        from sync_app.core.secure_config_loader import load_secure_config
        from sync_app.core.integrations.commerce_provider import store_platform
        from sync_app.core.integrations.erp_provider import erp_schema_family, normalize_erp_provider_key

        cfg = load_secure_config(None) or {}
        platform = store_platform(cfg)
        url_key = "PS_URL" if platform == "prestashop" else "WC_URL"
        database = _database_scope_token(cfg)
        provider = normalize_erp_provider_key(cfg.get("ERP_PROVIDER"))
        if os.path.exists(marker_path):
            try:
                with open(marker_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
            except Exception:
                existing = None
            if not isinstance(existing, dict):
                return
            changed = False
            if existing.get("database") != database:
                existing["database"] = database
                changed = True
            if existing.get("erp_provider") != provider:
                existing["erp_provider"] = provider
                changed = True
            if not changed:
                return
            with open(marker_path, "w", encoding="utf-8") as f:
                json.dump(existing, f, ensure_ascii=False, indent=2)
            return
        data = {
            "platform": platform,
            "url": str(cfg.get(url_key) or "").strip(),
            "erp_family": erp_schema_family(cfg),
            "erp_provider": provider,
            "database": database,
            "created_at": time.time(),
        }
        with open(marker_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


SOURCE_DB_META = "peecha_source_database"
SOURCE_ERP_META = "peecha_source_erp"
SOURCE_LABEL_META = "peecha_source_label"
PS_LOCATION_PREFIX = "PeechaDB:"
_SITE_SKU_LIMIT = 64
_ERP_FA = {"dejavu": "دژاوو", "holoo": "هلو", "sepidar": "سپیدار", "dasht": "دشت"}


def current_source_erp(config=None) -> str:
    """دژاوو، هلو، دشت و سپیدار هر کدام نرم‌افزار جدا هستند."""
    try:
        from sync_app.core.integrations.erp_provider import normalize_erp_provider_key
    except Exception:
        return ""
    if config is None:
        try:
            from sync_app.core.secure_config_loader import load_secure_config

            config = load_secure_config(None) or {}
        except Exception:
            config = {}
    return normalize_erp_provider_key((config or {}).get("ERP_PROVIDER"))


def remember_selected_groups(config: dict) -> dict:
    """گروه‌های انتخاب‌شدهٔ همین نرم‌افزار را جدا نگه می‌دارد."""
    if not isinstance(config, dict):
        return config
    provider = current_source_erp(config)
    groups = [str(g).strip() for g in (config.get("SELECTED_SUB_GROUPS") or []) if str(g).strip()]
    by = dict(config.get("SELECTED_SUB_GROUPS_BY_ERP") or {})
    if provider:
        by[provider] = groups
    config["SELECTED_SUB_GROUPS_BY_ERP"] = by
    config["SELECTED_SUB_GROUPS"] = groups
    return config


def swap_selected_groups_for_provider(config: dict, old_provider: str, new_provider: str) -> dict:
    """با عوض شدن نرم‌افزار، گروه‌های قبلی ذخیره و گروه‌های نرم‌افزار جدید بار می‌شود."""
    if not isinstance(config, dict):
        return config
    old_provider = str(old_provider or "").strip().lower()
    new_provider = str(new_provider or "").strip().lower()
    by = dict(config.get("SELECTED_SUB_GROUPS_BY_ERP") or {})
    current = [str(g).strip() for g in (config.get("SELECTED_SUB_GROUPS") or []) if str(g).strip()]
    if old_provider:
        by[old_provider] = current
    config["SELECTED_SUB_GROUPS"] = list(by.get(new_provider) or []) if new_provider != old_provider else current
    if new_provider:
        by[new_provider] = list(config["SELECTED_SUB_GROUPS"])
    config["SELECTED_SUB_GROUPS_BY_ERP"] = by
    return config


def erp_source_label(provider: str) -> str:
    return _ERP_FA.get(str(provider or "").strip().lower(), str(provider or "").strip() or "نرم‌افزار دیگر")


def _connection_names(config=None) -> tuple[str, str]:
    """نام سرور و دیتابیس همان‌طور که در تنظیم اتصال ذخیره شده."""
    if config is None:
        try:
            from sync_app.core.secure_config_loader import load_secure_config

            config = load_secure_config(None) or {}
        except Exception:
            config = {}
    server = str((config or {}).get("SQL_SERVER") or "").strip()
    database = str((config or {}).get("SQL_DATABASE") or "").strip()
    if database.lower() == "master":
        database = ""
    return server, database


def source_product_mark(config=None) -> str:
    """برچسب روی کالا: نام سرور - نام دیتابیس."""
    server, database = _connection_names(config)
    return " - ".join(part for part in (server, database) if part)


def site_sku_for_source(erp_sku, config=None, limit: int = _SITE_SKU_LIMIT) -> str:
    """کد کالا روی سایت همان کد نرم‌افزار است.

    نام سرور و نام دیتابیس به کد یا نام کالا اضافه نمی‌شود. تفکیک
    سایت‌ها و دیتابیس‌ها با پروفایل و پوشهٔ لینک انجام می‌شود.
    """
    del config, limit
    return str(erp_sku or "").strip()


def legacy_marked_sku(erp_sku, config=None, limit: int = _SITE_SKU_LIMIT) -> str:
    """کد قدیمیِ «سرور - دیتابیس - کد» — فقط برای پیدا کردن کالایی که قبلاً با این شکل ذخیره شده."""
    raw = str(erp_sku or "").strip()
    mark = source_product_mark(config)
    if not raw or not mark:
        return ""
    prefix = f"{mark} - "
    if raw.startswith(prefix):
        raw = raw[len(prefix):].strip()
    full = f"{prefix}{raw}"
    if len(full) <= limit:
        return full
    room = limit - len(raw) - 3
    if room < 1:
        return ""
    short = mark[:room].rstrip(" -")
    return f"{short} - {raw}"


def erp_code_from_site_sku(site_sku, config=None) -> str:
    """کد نرم‌افزار را از کد سایت برمی‌گرداند. پیشوند قدیمیِ سرور و دیتابیس برداشته می‌شود."""
    text = str(site_sku or "").strip()
    if not text:
        return ""
    mark = source_product_mark(config)
    prefix = f"{mark} - " if mark else ""
    if prefix and text.startswith(prefix):
        return text[len(prefix):].strip()
    if " - " in text:
        tail = text.rsplit(" - ", 1)[-1].strip()
        legacy = legacy_marked_sku(tail, config)
        if tail and legacy and legacy.casefold() == text.casefold():
            return tail
    return text


def site_sku_matches_erp(site_sku, erp_sku, config=None) -> bool:
    site = str(site_sku or "").strip()
    erp = str(erp_sku or "").strip()
    if not site or not erp:
        return False
    if site.casefold() == erp.casefold():
        return True
    from sync_app.core.site_sku_numbering import collision_index

    if collision_index(site, erp) is not None:
        return True
    legacy = legacy_marked_sku(erp, config)
    return bool(legacy) and site.casefold() == legacy.casefold()


def order_line_erp_sku(site_sku, config=None) -> tuple[str, bool]:
    """کد خط سفارش برای دیتابیس وصل‌شده. خروجی دوم: خط مال سرور دیگری است."""
    text = str(site_sku or "").strip()
    if not text:
        return "", False
    code = erp_code_from_site_sku(text, config)
    if code != text:
        return code, False
    if source_product_mark(config) and text.count(" - ") >= 2:
        return "", True
    return text, False


def product_is_other_source(info, pid=None) -> bool:
    """کالای سایت مال سرور، دیتابیس یا نرم‌افزار دیگری است و نباید بازنویسی شود."""
    current_erp = current_source_erp()
    stamped_erp = source_erp_on_product(info)
    if current_erp and stamped_erp and stamped_erp != current_erp:
        return True
    current = _database_scope_token()
    stamped = source_database_on_product(info)
    if current and stamped and stamped.casefold() != current.casefold():
        return True
    if current and stamped and stamped.casefold() == current.casefold():
        return False
    try:
        pid_int = int(pid or (info or {}).get("id") or 0)
    except (TypeError, ValueError):
        pid_int = 0
    if pid_int and pid_int in product_ids_owned_by_other_databases():
        return True
    return False


def apply_source_product_identity(payload: dict, erp_sku, config=None) -> dict:
    """نام و کد کالا همان مقدار نرم‌افزار می‌ماند.

    اگر ارسال قبلی نام یا کد را با «سرور - دیتابیس» ساخته باشد، این‌جا برداشته می‌شود.
    """
    if not isinstance(payload, dict):
        return payload
    raw = str(erp_sku or payload.get("sku") or "").strip()
    if "sku" in payload and raw:
        payload["sku"] = raw
    mark = source_product_mark(config)
    name = str(payload.get("name") or "").strip()
    if name and mark:
        prefix = f"{mark} - "
        if name.startswith(prefix):
            payload["name"] = name[len(prefix):].strip()
    meta = [
        item for item in (payload.get("meta_data") or [])
        if not (isinstance(item, dict) and str(item.get("key") or "") == SOURCE_LABEL_META)
    ]
    if meta != (payload.get("meta_data") or []):
        payload["meta_data"] = meta
    return payload


def stamp_payload_source_database(payload: dict, config=None) -> dict:
    """نام نرم‌افزار و دیتابیس فعلی را روی محصول سایت می‌نویسد."""
    if not isinstance(payload, dict):
        return payload
    token = _database_scope_token(config)
    provider = current_source_erp(config)
    if not token and not provider:
        return payload
    meta = [
        item for item in (payload.get("meta_data") or [])
        if not (
            isinstance(item, dict)
            and str(item.get("key") or "") in (SOURCE_DB_META, SOURCE_ERP_META)
        )
    ]
    if token:
        meta.append({"key": SOURCE_DB_META, "value": token})
    if provider:
        meta.append({"key": SOURCE_ERP_META, "value": provider})
    payload["meta_data"] = meta
    return payload


def _meta_value(info, key: str) -> str:
    for item in (info or {}).get("meta_data") or []:
        if isinstance(item, dict) and str(item.get("key") or "") == key:
            return str(item.get("value") or "").strip()
    return ""


def source_database_on_product(info) -> str:
    return _meta_value(info, SOURCE_DB_META)


def source_erp_on_product(info) -> str:
    return _meta_value(info, SOURCE_ERP_META).lower()


def ps_location_for_source_database(token: str, current_location: str = "") -> str:
    """مکان انبار پرستاشاپ فقط وقتی خالی یا مال خود پیچا باشد پر می‌شود."""
    current = str(current_location or "")
    if current and not current.startswith(PS_LOCATION_PREFIX):
        return current
    token = str(token or "").strip()
    if not token:
        return current
    stamp = f"{PS_LOCATION_PREFIX}{token}"
    if len(stamp) > 64:
        return current
    return stamp


def reject_foreign_product(sku: str, pid: int, info, *, manual: bool = False, check_other_map: bool = False) -> None:
    """تطبیق دستی همیشه مجاز است. ارسال خودکار روی کالای دیتابیس دیگر نوشته نمی‌شود."""
    if manual:
        return
    current_erp = current_source_erp()
    stamped_erp = source_erp_on_product(info)
    if current_erp and stamped_erp and stamped_erp != current_erp:
        raise RuntimeError(
            f"[{sku}] محصول #{int(pid)} روی سایت به نرم‌افزار «{erp_source_label(stamped_erp)}» وصل است. "
            "دژاوو، هلو، دشت و سپیدار روی کالای یکدیگر نوشته نمی‌شوند. "
            "اگر باید همین کالا وصل شود، از تطبیق دستی استفاده کنید."
        )
    current = _database_scope_token()
    stamped = source_database_on_product(info)
    if current and stamped and stamped != current:
        raise RuntimeError(
            f"[{sku}] محصول #{int(pid)} روی سایت به دیتابیس «{stamped}» وصل است. "
            "عنوان و قیمت دیتابیس فعلی روی آن نوشته نشد. "
            "اگر باید همین کالا وصل شود، از تطبیق دستی استفاده کنید."
        )
    if check_other_map and int(pid) in product_ids_owned_by_other_databases():
        raise RuntimeError(
            f"[{sku}] محصول #{int(pid)} روی این سایت قبلاً به دیتابیس دیگری وصل شده است. "
            "قیمت، موجودی و متغیر دیتابیس فعلی روی آن نوشته نشد تا قاطی نشود. "
            "اگر باید همین محصول وصل شود، از تطبیق دستی استفاده کنید."
        )


_other_db_product_ids: tuple[str, set[int]] | None = None


def product_ids_owned_by_other_databases() -> set[int]:
    """شناسهٔ محصولاتی که در نگاشتِ دیتابیسِ دیگری برای همین سایت ثبت شده‌اند."""
    from sync_app.core.site_ownership import other_owned_ids

    return other_owned_ids("products")


def reconfigure_app_logging():
    """بعد از تعویض پروفایل، مسیر sync.log به‌روز شود."""
    global LOG_FILE
    LOG_FILE = app_path("sync.log")
    logger = logging.getLogger("SyncApp")
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(name)s - %(message)s')
    for handler in list(logger.handlers):
        if isinstance(handler, logging.handlers.RotatingFileHandler):
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass
    log_dir = os.path.dirname(LOG_FILE)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
    try:
        file_handler = logging.handlers.RotatingFileHandler(
            LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=2, encoding='utf-8'
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError:
        pass

BASE_DIR = get_base_path()
LOG_FILE = app_path("sync.log")


class SafeConsoleHandler(logging.StreamHandler):
    """ کنسول ویندوز encoding بد """

    def __init__(self, stream=None):
        stream = stream or sys.stderr or sys.stdout
        if stream is None:
            stream = io.StringIO()
        elif hasattr(stream, "buffer") and not isinstance(stream, io.TextIOBase):
            stream = io.TextIOWrapper(stream.buffer, encoding=getattr(stream, "encoding", None) or "utf-8", errors="replace")
        self._fallback_encoding = getattr(stream, "encoding", None) or "utf-8"
        super().__init__(stream)

    def emit(self, record):
        try:
            message = self.format(record)
            stream = self.stream
            try:
                stream.write(message + self.terminator)
            except UnicodeEncodeError:
                # encoding نداشت replace بزن
                safe_message = message.encode(self._fallback_encoding, errors="replace").decode(self._fallback_encoding, errors="replace")
                stream.write(safe_message + self.terminator)
            self.flush()
        except Exception:
            self.handleError(record)

def setup_logger(name):
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger

    # duplicate log نشه
    logger.propagate = False

    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(name)s - %(message)s')
    log_dir = os.path.dirname(LOG_FILE)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
    try:
        file_handler = logging.handlers.RotatingFileHandler(
            LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=2, encoding='utf-8'
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError:
        pass

    console_handler = SafeConsoleHandler()
    console_handler.setFormatter(formatter)
    exe = os.path.basename(sys.executable or "").lower()
    if "pythonw" not in exe and sys.stderr is not None:
        logger.addHandler(console_handler)

    return logger

log = setup_logger("SyncApp")


def clear_filtered_logs(tokens: Iterable[str]) -> int:
    """ خطوط sync.log که token دارن پاک می‌شن """
    token_list = [str(t).strip().lower() for t in (tokens or []) if str(t).strip()]
    log_path = app_path("sync.log")
    if not token_list or not os.path.exists(log_path):
        return 0

    with open(log_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    kept = []
    removed = 0
    for line in lines:
        low = line.lower()
        if any(tok in low for tok in token_list):
            removed += 1
            continue
        kept.append(line)

    with open(log_path, "w", encoding="utf-8") as f:
        f.writelines(kept)

    return removed

def check_sql_connection(config=None, update_config_status=True):
    """ (ok, message) """
    if config is None:
        from secure_config_loader import load_secure_config
        config = load_secure_config(log)

    from sync_app.core.sql_connection_helper import open_sql_connection, format_db_error

    server = (config.get("SQL_SERVER") or "").strip()
    database = (config.get("SQL_DATABASE") or "").strip()
    if not server or not database:
        return (False, "تنظیمات SQL ناقص است (Server یا Database خالی است).")

    try:
        conn, auth_mode, _ = open_sql_connection(config, timeout=8)
        conn.close()
        return (True, f"اتصال برقرار شد ({auth_mode})")
    except Exception as e:
        return (False, format_db_error(e)[:300])

def check_woocommerce_connection(config=None, update_config_status=True):
    """ (ok, message, currency) """
    if config is None:
        from secure_config_loader import load_secure_config
        config = load_secure_config(log)

    WC_URL = config.get("WC_URL")
    WC_CONSUMER_KEY = config.get("WC_CONSUMER_KEY")
    WC_CONSUMER_SECRET = config.get("WC_CONSUMER_SECRET")
    WC_TIMEOUT = config.get("WC_TIMEOUT", 120)

    currency_code = "N/A"

    if not all([WC_URL, WC_CONSUMER_KEY, WC_CONSUMER_SECRET]):
        return (False, "تنظیمات API ووکامرس کامل نیستند.", currency_code)

    try:
        from woocommerce import API

        wcapi = API(
            url=WC_URL,
            consumer_key=WC_CONSUMER_KEY,
            consumer_secret=WC_CONSUMER_SECRET,
            version="wc/v3",
            timeout=WC_TIMEOUT
        )

        status_response = wcapi.get("system_status").json()
        if not isinstance(status_response, dict) or 'database' not in status_response:
            error_message = status_response.get('message', 'خطای احراز هویت یا دسترسی. کلیدها را بررسی کنید.')
            return (False, error_message, currency_code)

        settings_response = wcapi.get("settings/general").json()
        for item in settings_response:
            if item.get("id") == "woocommerce_currency":
                currency_code = item.get("value", "N/A").upper()
                break

        return (True, f"اتصال موفق. سایت: {status_response.get('site_url')}", currency_code)

    except requests.exceptions.Timeout:
        return (False, "زمان اتصال به ووکامرس به پایان رسید (Timeout).", currency_code)
    except requests.exceptions.RequestException as req_err:
        return (False, f"خطای شبکه/پروتکل: {req_err}", currency_code)
    except Exception as e:
        return (False, f"خطای کلی اتصال ووکامرس: {e}", currency_code)
