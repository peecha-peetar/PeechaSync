import pyodbc
import re
from collections import defaultdict

# ---------------------------------------------------------
# 📌 importهای پکیجی (سازگار با EXE)
# ---------------------------------------------------------
try:
    from sync_app.core.secure_config_loader import load_secure_config
    from sync_app.core.sync_utils import log
    from sync_app.core.customer_context import get_fixed_customer_code, resolve_order_customer_code
    from sync_app.core.sql_connection_helper import connect_with_fallback
    from sync_app.core.wc_api_helper import wc_endpoint, get_wc_auth
    from sync_app.core.currency_helper import wc_total_to_erp_amount
except ImportError:
    class MockLog:
        def info(self, msg): print("INFO:", msg)
        def error(self, msg): print("ERROR:", msg)
        def warning(self, msg): print("WARN:", msg)
    log = MockLog()
    def load_secure_config(_): return {}


# ---------------------------------------------------------
# 📌 تنظیمات زمان اجرا (برای جلوگیری از مشکل import زودهنگام)
# ---------------------------------------------------------
SQL_CONN_STRING = ""
WC_API_URL_BASE = ""
WC_CONSUMER_KEY = ""
WC_CONSUMER_SECRET = ""
WC_AUTH = ("", "")
WC_ORDERS_ENDPOINT = ""
DEFAULT_CUSTOMER_CODE = "00005"


def is_ps_mode(config=None) -> bool:
    from sync_app.core.integrations.commerce_provider import is_prestashop

    return is_prestashop(config or load_secure_config(None) or {})


def init_runtime_config():
    global SQL_CONN_STRING, WC_API_URL_BASE, WC_CONSUMER_KEY, WC_CONSUMER_SECRET
    global WC_AUTH, WC_ORDERS_ENDPOINT, DEFAULT_CUSTOMER_CODE

    config = load_secure_config(None) or {}

    SQL_CONN_STRING = config.get("SQL_CONN_STRING", "")
    WC_API_URL_BASE = config.get("WC_URL", "")
    WC_CONSUMER_KEY, WC_CONSUMER_SECRET = get_wc_auth(config)
    WC_AUTH = (WC_CONSUMER_KEY, WC_CONSUMER_SECRET)
    WC_ORDERS_ENDPOINT = wc_endpoint(WC_API_URL_BASE, "orders")
    DEFAULT_CUSTOMER_CODE = get_fixed_customer_code(config)


# ---------------------------------------------------------
# 📌 اعتبارسنجی اولیه تنظیمات
# ---------------------------------------------------------
def validate_config():
    if not SQL_CONN_STRING:
        raise RuntimeError("SQL_CONN_STRING خالی است.")
    if not WC_API_URL_BASE or not WC_CONSUMER_KEY or not WC_CONSUMER_SECRET:
        raise RuntimeError("تنظیمات WooCommerce ناقص است.")


# ---------------------------------------------------------
# 📌 توابع کمکی SKU و واریانت
# ---------------------------------------------------------
def parse_sku(sku: str):
    sku = (sku or "").strip()
    if not sku:
        return None, None, None
    parts = sku.split("-")
    a_code = parts[0] if parts else None
    poshak_id_c = None
    if len(parts) >= 2 and parts[1].startswith("V"):
        try:
            poshak_id_c = int(parts[1][1:])
        except ValueError:
            poshak_id_c = None
    return a_code, poshak_id_c, parts


def resolve_variant_by_codes(cursor, a_code, poshak_id_c):
    cursor.execute("""
        SELECT PoshakID, PoshakId_C
        FROM ItemArticle
        WHERE A_Code = ? AND CAST(PoshakId_C AS INT) = ?
    """, (a_code, int(poshak_id_c)))
    row = cursor.fetchone()
    if row:
        return int(row[0]), int(row[1])
    return None, None


def resolve_variant_by_names(cursor, a_code, size_name, color_name):
    cursor.execute("""
        SELECT ia.PoshakID, ia.PoshakId_C
        FROM ((Poshak AS SizeTable 
            INNER JOIN Poshak AS RangTable ON SizeTable.ID = RangTable.ParentID)
            INNER JOIN ItemArticle AS ia ON RangTable.ID = ia.PoshakID)
        WHERE ia.A_Code = ? AND SizeTable.A_Name = ? AND RangTable.A_Name = ?
    """, (a_code, size_name, color_name))
    row = cursor.fetchone()
    if row:
        return int(row[0]), int(row[1])
    cursor.execute("""
        SELECT ia.PoshakID, ia.PoshakId_C
        FROM ItemArticle ia
        LEFT JOIN Poshak AS SizeTable ON ia.PoshakID = SizeTable.ID
        LEFT JOIN Poshak AS ColorTable ON CAST(ia.PoshakId_C AS INT) = ColorTable.ID
        WHERE ia.A_Code = ?
          AND ISNULL(SizeTable.A_Name, '') = ?
          AND ISNULL(ColorTable.A_Name, '') = ?
    """, (a_code, size_name, color_name))
    row = cursor.fetchone()
    if row:
        return int(row[0]), int(row[1])
    return None, None


def infer_line_item_sku(item):
    """اگر ووکامرس SKU خالی فرستاد، از نام خط یا product_id استخراج می‌کنیم."""
    sku = (item.get("sku") or "").strip()
    if sku:
        return sku

    name = (item.get("name") or "").strip()
    m = re.search(r"(\d{7})\s*[-_]?\s*(?:V|variant)\s*(\d+)", name, re.I)
    if m:
        return f"{m.group(1)}-V{m.group(2)}"
    m = re.search(r"(\d{7})-V(\d+)", name, re.I)
    if m:
        return f"{m.group(1)}-V{m.group(2)}"
    m = re.search(r"\b(\d{7})\b", name)
    if m:
        return m.group(1)

    product_id = int(item.get("product_id") or 0)
    if product_id > 0:
        try:
            from sync_app.core.wc_sync_helper import wc_rest_request

            cfg = load_secure_config(None) or {}
            resp = wc_rest_request(cfg, "GET", f"products/{product_id}", timeout=20)
            if resp.status_code == 200:
                return (resp.json().get("sku") or "").strip()
        except Exception:
            pass
    return ""


def resolve_line_item_variant(cursor, item):
    """تطبیق یک خط سفارش ووکامرس/پرستاشاپ به کد کالا و واریانت ERP."""
    # حالتِ ۱ از تبِ «تطبیقِ ساختاری»: این واریانتِ سایت در واقع یک SKUِ
    # سادهٔ ERPِ مستقله (نه واریانتِ خودِ محصول) — قبل از هر تلاشِ دیگه‌ای
    # چک می‌کنیم، چون SKUِ خودِ این واریانت رویِ سایت با کدِ ERP فرقی داره.
    try:
        site_parent_id = int(item.get("product_id") or 0)
        site_variation_id = int(item.get("variation_id") or 0)
    except (TypeError, ValueError):
        site_parent_id = site_variation_id = 0
    if site_parent_id and site_variation_id:
        from sync_app.core.structure_mismatch_override import find_erp_sku_for_site_variation

        forced_sku = find_erp_sku_for_site_variation(site_parent_id, site_variation_id)
        if forced_sku:
            return forced_sku, None, None, forced_sku

    # حالتِ ۲ از تبِ «تطبیقِ ساختاری» (ERP متغیر ↔ سایت ساده)، نسخه‌یِ
    # id-based و اولویت‌دار — رفعِ باگ: نسخه‌یِ قدیمی (پایین‌تر) فقط از رویِ
    # تطبیقِ متنیِ SKU کار می‌کرد که با فرضِ «SKUِ سایت == کدِ ERP» درست بود؛
    # دقیقاً همون سناریویی که این قابلیت براش ساخته شده («سایت از قبل این
    # رو به‌عنوانِ یک محصولِ ساده با SKUِ خودش داره») اون فرض رو نقض می‌کنه.
    # این‌جا با idِ محصولِ سایت (نه متنِ SKU) مستقیم نگاشتِ درست رو پیدا
    # می‌کنیم — دقیقاً هم‌الگویِ حالتِ ۱ بالا.
    if site_parent_id and not site_variation_id:
        from sync_app.core.structure_mismatch_override import (
            find_force_simple_parent_sku_for_site_product, get_force_simple_source,
        )

        forced_parent_sku = find_force_simple_parent_sku_for_site_product(site_parent_id)
        if forced_parent_sku:
            source_sku = get_force_simple_source(forced_parent_sku)
            if source_sku:
                _src_code, src_poshak_id_c, _src_parts = parse_sku(source_sku)
                if src_poshak_id_c is not None:
                    forced_poshak_id, forced_r_arcode_c = resolve_variant_by_codes(
                        cursor, forced_parent_sku, src_poshak_id_c
                    )
                    if forced_poshak_id is not None and forced_r_arcode_c is not None:
                        return forced_parent_sku, forced_poshak_id, forced_r_arcode_c, infer_line_item_sku(item)

    site_sku = infer_line_item_sku(item)
    from sync_app.core.sync_utils import order_line_erp_sku

    sku, other_source = order_line_erp_sku(site_sku)
    if other_source:
        log.warning(
            "خط سفارش مال سرور/دیتابیس دیگری است و در دیتابیس فعلی ثبت نمی‌شود: "
            f"{site_sku}"
        )
        return None, None, None, site_sku
    a_code, poshak_id_c, parts = parse_sku(sku)

    poshak_id_f = None
    r_arcode_c = None

    if a_code and poshak_id_c is not None:
        poshak_id_f, r_arcode_c = resolve_variant_by_codes(cursor, a_code, poshak_id_c)

    if (poshak_id_f is None or r_arcode_c is None) and a_code and len(parts) >= 3:
        size_name = parts[1]
        color_name = parts[2]
        poshak_id_f, r_arcode_c = resolve_variant_by_names(cursor, a_code, size_name, color_name)

    # واریانت از متادیتای خط سفارش (محصول متغیر ووکامرس)
    if (poshak_id_f is None or r_arcode_c is None) and a_code:
        meta = item.get("meta_data") or []
        size_name = ""
        color_name = ""
        for m in meta:
            key = (m.get("key") or "").lower()
            val = (m.get("value") or "").strip()
            if key in ("pa_size", "size", "سایز"):
                size_name = val
            elif key in ("pa_color", "color", "رنگ"):
                color_name = val
        if size_name or color_name:
            poshak_id_f, r_arcode_c = resolve_variant_by_names(
                cursor, a_code, size_name or "", color_name or ""
            )

    # حالتِ ۲ از تبِ «تطبیقِ ساختاری»: این کدِ ERP رویِ سایت به‌عنوانِ یک
    # محصولِ سادهٔ بدونِ انتخابِ رنگ/سایز فروخته می‌شه، پس خطِ سفارش هیچ
    # نشونه‌ای از زیرواریانت نداره — باید همون زیرواریانتِ ثابتی که کاربر
    # در تبِ «تطبیقِ ساختاری» به‌عنوانِ منبعِ قیمت/موجودی انتخاب کرده،
    # به فروش نسبت داده بشه.
    if (poshak_id_f is None or r_arcode_c is None) and a_code:
        from sync_app.core.structure_mismatch_override import get_force_simple_source

        source_sku = get_force_simple_source(a_code)
        if source_sku:
            _src_code, src_poshak_id_c, _src_parts = parse_sku(source_sku)
            if src_poshak_id_c is not None:
                poshak_id_f, r_arcode_c = resolve_variant_by_codes(cursor, a_code, src_poshak_id_c)

    return a_code, poshak_id_f, r_arcode_c, sku


def _format_qty(qty):
    qty = float(qty or 0)
    if qty <= 0:
        return "0"
    if abs(qty - round(qty)) < 1e-9:
        return str(int(round(qty)))
    return str(qty).rstrip("0").rstrip(".")


def build_r_commen(cursor, poshak_id_f, qty):
    """
    متن چاپ فاکتور: سایز-رنگ*تعداد (نام‌ها از جدول Poshak، مثل نمونه اکسل کارفرما).
    """
    if not poshak_id_f:
        return ""
    cursor.execute("""
        SELECT parent.A_Name AS size_name, child.A_Name AS color_name
        FROM Poshak AS child
        INNER JOIN Poshak AS parent ON child.ParentID = parent.ID
        WHERE child.ID = ?
    """, (int(poshak_id_f),))
    row = cursor.fetchone()
    if not row:
        return ""
    size_name = (row[0] or "").strip()
    color_name = (row[1] or "").strip()
    if not size_name and not color_name:
        return ""
    if size_name and color_name:
        return f"{size_name}-{color_name}*{_format_qty(qty)}"
    return f"{size_name or color_name}*{_format_qty(qty)}"


def _line_unit_price(item, config):
    qty = float(item.get("quantity", 0) or 0.0)
    if qty <= 0:
        return 0.0
    price_val = item.get("price")
    if price_val is None:
        subtotal = float(item.get("subtotal", 0) or 0.0)
        price_val = subtotal / qty if qty > 0 else subtotal
    return wc_total_to_erp_amount(price_val, config)


def _as_amount(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def order_payable_amount(order, config) -> float:
    """مبلغ قابل‌ثبت در سربرگ فاکتور ERP.

    اگر سایت جمع نهایی را فرستاده باشد (ووکامرس total، پرستاشاپ
    total_paid_tax_incl) همان استفاده می‌شود: کالا + مالیات + ارسال +
    کارمزد، بعد از تخفیف. وگرنه جمع فی خطوط به اضافهٔ ارسال و کارمزد.
    """
    site_total = order.get("total") if isinstance(order, dict) else None
    if site_total not in (None, ""):
        amount = wc_total_to_erp_amount(site_total, config)
        if amount > 0:
            return amount

    total = 0.0
    for item in (order or {}).get("line_items") or []:
        qty = float(item.get("quantity", 0) or 0.0)
        if qty <= 0:
            continue
        total += _line_unit_price(item, config) * qty

    extra = _as_amount((order or {}).get("shipping_total")) + _as_amount((order or {}).get("shipping_tax"))
    for fee in (order or {}).get("fee_lines") or []:
        if isinstance(fee, dict):
            extra += _as_amount(fee.get("total")) + _as_amount(fee.get("total_tax"))
    return total + wc_total_to_erp_amount(extra, config)


def _calculate_order_sum_price(order, config):
    """جمع قابل‌پرداخت سفارش برای SumPrice."""
    return order_payable_amount(order, config)


# ---------------------------------------------------------
# 📌 به‌روزرسانی وضعیت سفارش در ووکامرس
# ---------------------------------------------------------
def mark_order_completed(order_id) -> bool:
    if is_ps_mode():
        # طبق تصمیم کاربر: فعلاً وضعیت سفارش روی پرستاشاپ تغییر داده نمی‌شود —
        # فقط در ERP ثبت می‌شود.
        return True
    try:
        from sync_app.core.wc_sync_helper import wc_rest_request

        cfg = load_secure_config(None) or {}
        resp = wc_rest_request(
            cfg, "PUT", f"orders/{order_id}", json_body={"status": "completed"}, timeout=30,
        )
        if int(getattr(resp, "status_code", 0) or 0) >= 400:
            log.error(
                f"❌ خطا در آپدیت وضعیت سفارش {order_id} در ووکامرس: "
                f"HTTP {resp.status_code} — {getattr(resp, 'text', '')[:300]}"
            )
            return False
        log.info(f"✅ وضعیت سفارش {order_id} در ووکامرس به 'completed' تغییر کرد.")
        return True
    except Exception as e:
        log.error(f"❌ خطا در آپدیت وضعیت سفارش {order_id} در ووکامرس: {e}")
        return False


def fetch_wc_processing_orders(config, timeout=30) -> list:
    """همهٔ سفارش‌های processing، صفحه‌به‌صفحه.

    ووکامرس بدون per_page فقط ۱۰ سفارش اول را برمی‌گرداند. پیش‌نمایش تب
    تا ۱۰۰ تا را نشان می‌دهد؛ این تابع همان صف را تا آخر می‌خواند.
    """
    from sync_app.core.wc_sync_helper import wc_http_error_message, wc_rest_request

    orders: list = []
    page = 1
    while page <= 50:
        response = wc_rest_request(
            config,
            "GET",
            "orders",
            params={
                "status": "processing",
                "per_page": 100,
                "page": page,
                "orderby": "date",
                "order": "desc",
            },
            timeout=timeout,
        )
        code = int(getattr(response, "status_code", 0) or 0)
        if code >= 400:
            # صفحهٔ بعد از آخر معمولاً 400 است، نه لیست خالی.
            if page > 1:
                break
            raise RuntimeError(wc_http_error_message(response, config, prefix="خطا در دریافت سفارشات"))
        batch = response.json()
        if not isinstance(batch, list) or not batch:
            break
        orders.extend(batch)
        log.info(f"📡 ووکامرس صفحه {page}: {len(batch)} سفارش processing")
        if len(batch) < 100:
            break
        page += 1
    return orders


def _order_sync_outcome(order_id, status: str, detail: str = "") -> dict:
    return {"id": order_id, "status": status, "detail": detail}


def finish_order_batch(orders, order_ids, outcomes: list) -> dict:
    """اگر چیزی جا مانده یا ثبت نشده، به‌جای پیام موفقیت خطا برمی‌گرداند."""
    inserted = [o for o in outcomes if o.get("status") == "inserted"]
    problems = [o for o in outcomes if o.get("status") not in ("inserted", "duplicate")]
    fetched_ids = {int(o.get("id") or 0) for o in orders}
    missing = []
    if order_ids is not None:
        missing = sorted(int(i) for i in order_ids if int(i) not in fetched_ids)

    if not problems and not missing:
        log.info("✅ پایان عملیات همگام‌سازی سفارشات.")
        return {"ok": True, "orders": len(inserted)}

    lines = []
    labels = {
        "failed": "خطا در ثبت",
        "incomplete": "ناقص ماند و ثبت نشد (قلم بدون کالای ERP)",
        "empty": "هیچ قلم معتبری نداشت و ثبت نشد",
        "inserted_status_failed": "در ERP ثبت شد ولی وضعیت سایت به تکمیل‌شده نرفت",
        "split_pending": "بخش این سرور ثبت شد یا منتظر ماند؛ بخش سرور دیگر هنوز باز است و سفارش سایت بسته نشد",
    }
    for outcome in problems:
        label = labels.get(outcome.get("status"), outcome.get("status"))
        detail = outcome.get("detail") or ""
        extra = f" — {detail}" if detail else ""
        lines.append(f"سفارش {outcome.get('id')}: {label}{extra}")
    if missing:
        shown = ", ".join(str(i) for i in missing[:30])
        lines.append(
            "این سفارش‌ها پیدا شدند ولی وضعیتشان قابل انتقال نیست و ثبت نشدند. "
            "ووکامرس فقط «در حال انجام» را می‌برد و پرستاشاپ فقط «پرداخت‌شده» را: "
            + shown
        )
    message = "همگام‌سازی سفارش کامل نشد.\n" + "\n".join(lines)
    log.error(message)
    raise RuntimeError(message)


_column_max_length_cache: dict[tuple[str, str], int | None] = {}


def _column_max_length(cursor, table: str, column: str) -> int | None:
    """حداکثرِ طولِ واقعیِ ستون (از INFORMATION_SCHEMA، نه فرض) — کش‌شده
    چون این تابع در هر سفارش چندبار صدا زده می‌شه ولی طولِ ستون بینِ
    سفارش‌ها ثابته. اگه کوئری با خطا مواجه بشه (مثلاً دسترسیِ ناکافی)،
    None برمی‌گرده — یعنی هیچ کوتاه‌سازی‌ای انجام نمی‌شه (رفتارِ قبلی)."""
    key = (table, column)
    if key in _column_max_length_cache:
        return _column_max_length_cache[key]
    max_len = None
    try:
        cursor.execute(
            "SELECT CHARACTER_MAXIMUM_LENGTH FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_NAME = ? AND COLUMN_NAME = ?",
            (table, column),
        )
        row = cursor.fetchone()
        if row and row[0] is not None:
            n = int(row[0])
            if n > 0:
                max_len = n
    except Exception:
        max_len = None
    _column_max_length_cache[key] = max_len
    return max_len


def _fit_to_column(cursor, table: str, column: str, value, *, order_id=None) -> str:
    """مقدارِ رشته‌ای رو به حداکثرِ طولِ واقعیِ ستونِ دیتابیس کوتاه می‌کنه —
    رفعِ خطایِ SQL Server 22001 «String or binary data would be
    truncated» که قبلاً باعثِ رول‌بک/شکستِ کاملِ ثبتِ سفارش می‌شد (مثلاً
    وقتی نامِ کالا/کدِ دستی طولانی‌تر از ستونِ RqDetailِ این نسخهٔ دیتابیس
    بود، یا کامنتِ سایز/رنگِ چندین واریانتِ یک کد در یک سفارش رویِ هم
    جمع می‌شد و طولانی می‌شد)."""
    text = str(value or "")
    max_len = _column_max_length(cursor, table, column)
    if max_len and len(text) > max_len:
        log.warning(
            f"⚠️ سفارش {order_id}: مقدارِ ستونِ {table}.{column} ({len(text)} کاراکتر) "
            f"از حداکثرِ مجازِ دیتابیس ({max_len} کاراکتر) بیشتره — کوتاه شد تا خطایِ "
            "SQL رخ نده (ممکنه لازم باشه بعداً دستی در دژاوو تصحیح کنید)."
        )
        return text[:max_len]
    return text


# ---------------------------------------------------------
# 📌 درج سفارش در دژاوو
# ---------------------------------------------------------
def insert_order(order):
    order_id = order.get("id")
    config = load_secure_config(None) or {}
    from sync_app.core.split_order import plan_split, record_split, split_closed

    plan = plan_split(order, config)
    total_price = _calculate_order_sum_price(order, config)
    log.info(f"💰 SumPrice سفارش {order_id}: {total_price:,.0f} (جمع خطوط)")
    conn = None
    try:
        conn, _auth_mode, _conn_str = connect_with_fallback(config, timeout=15)
        cursor = conn.cursor()

        cursor.execute("SELECT TOP 1 RqIndex, R_Date FROM RqTitle WHERE RqIndex2 = ? ORDER BY RqIndex DESC", (order_id,))
        existing_row = cursor.fetchone()
        if existing_row:
            from sync_app.core.integrations.erp_provider import erp_provider_label
            from sync_app.core.order_import_ledger import (
                DIFFERENT, UNKNOWN, erp_row_predates_order, ledger_verdict, record_imported_order,
            )

            # شماره‌یِ سفارشِ سایت یکتا نیست: بعد از ریستِ سایت (یا با سایتِ
            # دیگری رویِ همین ERP) از اول شروع می‌شه. فقط وقتی «قبلاً ثبت شده»
            # حساب می‌شه که همون سفارش باشه، نه یک سفارشِ تازه با شماره‌یِ تکراری.
            verdict = ledger_verdict(order_id, order)
            erp_inserted_at = existing_row[1] if len(existing_row) > 1 else None
            recycled = verdict == DIFFERENT or (
                verdict == UNKNOWN and erp_row_predates_order(erp_inserted_at, order)
            )
            if not recycled:
                if verdict == UNKNOWN:
                    record_imported_order(order_id, order)
                if plan["active"]:
                    state = record_split(
                        order, config,
                        own_mark=plan["own_mark"],
                        own_status="inserted",
                        own_skus=[],
                        own_amount=0,
                        own_invoice=str(existing_row[0]),
                        others=plan["others"],
                        unassigned=[],
                        shipping_on=plan["shipping_on"],
                        shipping_amount=plan["shipping_amount"],
                    )
                    if split_closed(state):
                        if mark_order_completed(order_id):
                            return _order_sync_outcome(order_id, "duplicate")
                        return _order_sync_outcome(order_id, "inserted_status_failed")
                    log.info(f"ℹ️ سفارش {order_id} بخش این سرور را دارد؛ بخش سرور دیگر هنوز باز است.")
                    return _order_sync_outcome(order_id, "split_pending", state.get("note") or "")
                log.info(f"ℹ️ سفارش {order_id} قبلاً در {erp_provider_label(config)} ثبت شده — رد شد.")
                if mark_order_completed(order_id):
                    return _order_sync_outcome(order_id, "duplicate")
                return _order_sync_outcome(order_id, "inserted_status_failed")
            log.warning(
                f"⚠️ شماره‌یِ سفارشِ {order_id} قبلاً برایِ یک سفارشِ دیگه (قبل از ریستِ سایت یا از سایتِ دیگری) "
                f"در {erp_provider_label(config)} ثبت شده بود — این یک سفارشِ تازه‌ست و ثبت می‌شه."
            )

        customer_code = resolve_order_customer_code(order, config, cursor)
        customer_code = _fit_to_column(cursor, "RqTitle", "R_CusCode", customer_code, order_id=order_id)

        # درج در RqTitle و گرفتن RqIndex
        cursor.execute("""
            INSERT INTO RqTitle (
                RqIndex2, RqType, R_CusCode, R_Date, T_Date, T_Time, SumPrice,
                OkModir, UserName, ShowOrHide, R_Time
            )
            OUTPUT INSERTED.RqIndex
            VALUES (?, 'F', ?, GETDATE(), GETDATE(), GETDATE(),
                    ?, 0, 1, 1, GETDATE())
        """, (order_id, customer_code, total_price))
        rqindex_id = int(cursor.fetchone()[0])
        fac_code_str = f"{rqindex_id:06d}"

        # تجمیع خطوط بر اساس کد کالا — یک RQDetail + چند ItemFact
        groups = defaultdict(list)
        skipped = []

        for item in order.get("line_items", []):
            qty = float(item.get("quantity", 0) or 0.0)
            if qty <= 0:
                continue

            if plan["active"]:
                from sync_app.core.split_order import line_origin

                kind, _mark, _erp = line_origin(item.get("sku"), config, product_id=item.get("product_id"))
                if kind == "other":
                    continue

            a_code, poshak_id_f, r_arcode_c, sku = resolve_line_item_variant(cursor, item)
            if not a_code:
                skipped.append(sku or item.get("name") or "?")
                log.warning(f"⚠️ کدِ کالا شناسایی نشد: order={order_id}, sku='{sku}'")
                continue

            if poshak_id_f is None or r_arcode_c is None:
                # طبقِ ترِیسِ واقعیِ SQL Profiler از خودِ نرم‌افزارِ دژاوو (نه
                # حدس): وقتی کاربر مستقیم در دژاوو برایِ یک کالایِ کاملاً سادهٔ
                # ERP سفارش ثبت می‌کنه، فقط RqTitle + RqDetail درج می‌شه —
                # اصلاً هیچ ردیفی در ItemFact نمی‌سازه (ItemFact ظاهراً فقط
                # برایِ کالاهایِ دارایِ رنگ/سایز، برایِ کسرِ موجودیِ دقیقِ همون
                # واریانت لازمه). پس برایِ کالایِ کاملاً ساده، دیگه کلِ خط رو
                # رد نمی‌کنیم — عینِ خودِ دژاوو، فقط ردیفِ RqDetail رو می‌سازیم
                # و ردیفِ ItemFact رو براش نمی‌سازیم (پایین‌تر).
                if a_code:
                    from sync_app.core.variation_rules import product_is_variable

                    is_variable = product_is_variable(cursor, a_code)
                else:
                    is_variable = None
                if is_variable:
                    # کالا واقعاً متغیره (رنگ/سایز داره) ولی واریانتِ درست از
                    # رویِ این خطِ سفارش پیدا نشد — برایِ جلوگیری از نسبت‌دادنِ
                    # اشتباهِ فروش/موجودی به یک رنگ/سایزِ غلط، این خط رد می‌شه.
                    skipped.append(sku or item.get("name") or "?")
                    log.warning(f"⚠️ تطبیق واریانت یافت نشد: order={order_id}, sku='{sku}'")
                    continue
                # کالایِ کاملاً ساده‌ست — poshak_id_f خالی می‌مونه، پایین‌تر
                # برایِ این خط ItemFact ساخته نمی‌شه (نه خطا، نه رد شدنِ خط).

            unit_price = _line_unit_price(item, config)
            r_commen_part = build_r_commen(cursor, poshak_id_f, qty)
            groups[a_code].append({
                "poshak_id_f": poshak_id_f,
                "qty": qty,
                "unit_price": unit_price,
                "r_commen_part": r_commen_part,
                "item_name": (item.get("name") or "").strip(),
            })

        if not groups:
            conn.rollback()
            if plan["active"] and skipped:
                detail = ", ".join(skipped)
                record_split(
                    order, config,
                    own_mark=plan["own_mark"],
                    own_status="pending",
                    own_skus=[],
                    own_amount=0,
                    others=plan["others"],
                    unassigned=skipped,
                    shipping_on=plan["shipping_on"],
                    shipping_amount=plan["shipping_amount"],
                )
                log.error(
                    f"❌ سفارش {order_id} ناقص ماند و در ERP ثبت نشد. خطوط بدون کالای ERP: {detail}"
                )
                return _order_sync_outcome(order_id, "incomplete", detail)
            if plan["active"]:
                state = record_split(
                    order, config,
                    own_mark=plan["own_mark"],
                    own_status="",
                    own_skus=[],
                    own_amount=0,
                    others=plan["others"],
                    unassigned=skipped,
                    shipping_on=plan["shipping_on"],
                    shipping_amount=plan["shipping_amount"],
                )
                log.info(f"ℹ️ سفارش {order_id} کالای این سرور را ندارد و برای سرور دیگر باز می‌ماند.")
                return _order_sync_outcome(order_id, "split_pending", state.get("note") or "")
            log.warning(f"⚠️ سفارش {order_id} هیچ ردیف معتبری نداشت، رول‌بک شد.")
            return _order_sync_outcome(order_id, "empty")

        if skipped:
            conn.rollback()
            detail = ", ".join(skipped)
            if plan["active"]:
                record_split(
                    order, config,
                    own_mark=plan["own_mark"],
                    own_status="pending",
                    own_skus=[],
                    own_amount=0,
                    others=plan["others"],
                    unassigned=skipped,
                    shipping_on=plan["shipping_on"],
                    shipping_amount=plan["shipping_amount"],
                )
            log.error(
                f"❌ سفارش {order_id} ناقص ماند و در ERP ثبت نشد. خطوط بدون کالای ERP: {detail}"
            )
            return _order_sync_outcome(order_id, "incomplete", detail)

        if plan["active"]:
            own_amount = sum(
                float(variant["unit_price"]) * float(variant["qty"])
                for variants in groups.values()
                for variant in variants
            )
            total_price = own_amount + (plan["shipping_amount"] if plan["charge_shipping"] else 0)
            cursor.execute("UPDATE RqTitle SET SumPrice = ? WHERE RqIndex = ?", (total_price, rqindex_id))
            log.info(f"💰 SumPrice بخش این سرور برای سفارش {order_id}: {total_price:,.0f}")

        # R_Cost در دژاوو فی واحد است، نه مبلغ سطر. واریانت‌های یک کد با فی
        # یکسان در یک ردیف می‌مانند؛ اگر فی فرق کند ردیف جدا می‌گیرند تا
        # جمع سطر داخل فی کالا ننشیند.
        detail_index = 0
        for a_code, variants in groups.items():
            cursor.execute("SELECT A_code_c, A_name FROM Article WHERE A_code = ?", (a_code,))
            article_row = cursor.fetchone()
            a_code_c = article_row[0] if article_row else ""
            a_name = article_row[1] if article_row else (variants[0].get("item_name") or "")

            price_buckets = defaultdict(list)
            for variant in variants:
                price_buckets[round(float(variant["unit_price"]), 2)].append(variant)

            for unit_price, bucket in price_buckets.items():
                detail_index += 1
                total_qty = sum(v["qty"] for v in bucket)
                commen_parts = [v["r_commen_part"] for v in bucket if v["r_commen_part"]]
                r_commen = "/".join(commen_parts)
                if not r_commen:
                    r_commen = bucket[0].get("item_name") or a_name or ""

                # کوتاه‌سازیِ دفاعی طبقِ حداکثرِ طولِ واقعیِ هر ستون — وگرنه یک
                # کدِ دستیِ نامتعارف‌طولانی، یا نامِ کالا، یا کامنتِ سایز/رنگِ
                # چندین واریانتِ یک کد در یک سفارش (که رویِ هم جمع می‌شه)، کلِ
                # سفارش رو با خطایِ SQL 22001 رول‌بک می‌کرد.
                a_code_ins = _fit_to_column(cursor, "RqDetail", "R_ArCode", a_code, order_id=order_id)
                a_code_c_ins = _fit_to_column(cursor, "RqDetail", "R_ArCode_C", a_code_c, order_id=order_id)
                a_name_ins = _fit_to_column(cursor, "RqDetail", "R_ArName", a_name, order_id=order_id)
                r_commen_ins = _fit_to_column(cursor, "RqDetail", "R_Commen", r_commen, order_id=order_id)

                cursor.execute("""
                    INSERT INTO RqDetail (
                        RqIndex, RqType,
                        R_ArCode, R_ArCode_C,
                        R_ArName, R_Few, R_FewAval,
                        R_Cost, R_Commen, Unit_Code,
                        OkReceive, Show_Or_Hide, IndexHlp
                    )
                    VALUES (?, 'F',
                            ?, ?,
                            ?, ?, ?,
                            ?, ?, 0,
                            0, NULL, ?)
                """, (
                    rqindex_id,
                    a_code_ins, a_code_c_ins,
                    a_name_ins, total_qty, total_qty,
                    unit_price, r_commen_ins, detail_index
                ))

                for variant in bucket:
                    if variant["poshak_id_f"] is None:
                        # کالایِ کاملاً ساده — دقیقاً مثلِ خودِ دژاوو، ItemFact
                        # براش ساخته نمی‌شه (فقط RqDetailِ بالا کافیه).
                        continue
                    cursor.execute("""
                        INSERT INTO ItemFact (
                            Fac_Code, Fac_Type, A_Code, A_Index,
                            PoshakIDF, Few, [Index], Price, SelPriceID
                        )
                        VALUES (?, 'J', ?, ?, ?, ?, 0, 0, 1)
                    """, (
                        fac_code_str, a_code, detail_index,
                        variant["poshak_id_f"], variant["qty"]
                    ))

        conn.commit()
        from sync_app.core.order_import_ledger import record_imported_order

        record_imported_order(order_id, order)
        inserted_details = detail_index
        inserted_facts = sum(1 for v in groups.values() for variant in v if variant["poshak_id_f"] is not None)
        log.info(
            f"✅ سفارش {order_id} ثبت شد. "
            f"(RqIndex={rqindex_id}, RQDetail={inserted_details}, ItemFact={inserted_facts})"
        )
        if plan["active"]:
            own_amount = sum(
                float(variant["unit_price"]) * float(variant["qty"])
                for variants in groups.values()
                for variant in variants
            )
            state = record_split(
                order, config,
                own_mark=plan["own_mark"],
                own_status="inserted",
                own_skus=list(groups.keys()),
                own_amount=own_amount,
                own_invoice=str(rqindex_id),
                others=plan["others"],
                unassigned=[],
                shipping_on=plan["shipping_on"],
                shipping_amount=plan["shipping_amount"],
            )
            if not split_closed(state):
                log.info(f"ℹ️ سفارش {order_id} دو قسمتی است؛ بخش این سرور ثبت شد و سفارش سایت باز ماند.")
                return _order_sync_outcome(order_id, "split_pending", state.get("note") or "")
        if mark_order_completed(order_id):
            return _order_sync_outcome(order_id, "inserted")
        return _order_sync_outcome(order_id, "inserted_status_failed")

    except Exception as e:
        if conn:
            conn.rollback()
        log.error(f"❌ خطا در ثبت سفارش {order_id}: {e}")
        return _order_sync_outcome(order_id, "failed", str(e))

    finally:
        if conn:
            conn.close()


# ---------------------------------------------------------
# 📌 اجرای اصلی — پرستاشاپ
# ---------------------------------------------------------
def _main_prestashop(order_ids=None):
    from sync_app.core.ps_order_helper import ps_list_paid_orders

    cfg = load_secure_config(None) or {}
    if not SQL_CONN_STRING:
        raise RuntimeError("SQL_CONN_STRING خالی است.")

    try:
        orders = ps_list_paid_orders(cfg, timeout=60)
    except Exception as e:
        log.error(f"❌ خطا در دریافت سفارش‌های پرستاشاپ: {e}")
        raise RuntimeError(f"خطا در ارتباط با پرستاشاپ: {e}") from e

    if order_ids is not None:
        orders = [o for o in orders if int(o.get("id") or 0) in order_ids]

    log.info(f"📦 تعداد سفارش‌های پرداخت‌شده (valid=1): {len(orders)}")
    if not orders and not order_ids:
        log.info("ℹ️ سفارش جدیدی یافت نشد.")
        return {"ok": True, "orders": 0}

    outcomes = []
    for order in orders:
        outcomes.append(insert_order(order))
    return finish_order_batch(orders, order_ids, outcomes)


# ---------------------------------------------------------
# 📌 اجرای اصلی
# ---------------------------------------------------------
def main(order_ids=None):
    log.info("▶️ شروع همگام‌سازی سفارشات...")
    init_runtime_config()
    from sync_app.core.integrations.erp_provider import catalog_sync_block_reason
    from sync_app.core.secure_config_loader import load_secure_config

    blocked = catalog_sync_block_reason(load_secure_config(None) or {})
    if blocked:
        log.error(f"🛑 {blocked}")
        raise RuntimeError(blocked)

    if is_ps_mode():
        return _main_prestashop(order_ids)

    try:
        validate_config()
    except Exception as e:
        log.error(f"❌ خطا در تنظیمات: {e}")
        raise RuntimeError(f"خطا در تنظیمات: {e}") from e

    from sync_app.core.scripts.woocommerce_store_setup import (
        StorePagesNotReadyError,
        ensure_store_pages,
        store_pages_ready,
        store_setup_user_message,
    )
    from sync_app.core.wc_sync_helper import apply_network_overrides, format_wc_network_error

    cfg = load_secure_config(None) or {}
    apply_network_overrides(cfg)

    if not store_pages_ready(cfg):
        _log_store = "▸ بررسی صفحات Cart/Checkout..."
        log.info(_log_store)
        try:
            report = ensure_store_pages(cfg)
            if not report.get("ready"):
                raise StorePagesNotReadyError(store_setup_user_message())
        except StorePagesNotReadyError:
            raise
        except Exception as exc:
            raise StorePagesNotReadyError(
                f"{store_setup_user_message()}\n\n{format_wc_network_error(exc)}"
            ) from exc
    else:
        log.info("✅ صفحات Cart/Checkout آماده‌اند")

    try:
        cfg = load_secure_config(None) or {}
        orders = fetch_wc_processing_orders(cfg, timeout=30)

        if order_ids is not None:
            orders = [o for o in orders if int(o.get("id") or 0) in order_ids]

        log.info(f"📦 تعداد سفارش‌های دریافتی: {len(orders)}")

        if not orders and not order_ids:
            log.info("ℹ️ سفارش جدیدی یافت نشد.")
            return {"ok": True, "orders": 0}

        outcomes = []
        for order in orders:
            outcomes.append(insert_order(order))

    except StorePagesNotReadyError:
        raise
    except RuntimeError:
        raise
    except Exception as e:
        log.error(f"❌ خطا در ارتباط با ووکامرس: {e}")
        raise RuntimeError(f"خطا در ارتباط با ووکامرس: {e}") from e

    return finish_order_batch(orders, order_ids, outcomes)


if __name__ == "__main__":
    main()
