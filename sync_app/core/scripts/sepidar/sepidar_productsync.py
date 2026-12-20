"""POS.Item + ItemOpening + ItemGroupItem + ItemSalePrice — کالایِ سادهٔ
سپیدار/دشت (سپیدار ویژگی/متغیر نداره).

جهتِ سینک: ERP → سایت — دقیقاً مثلِ sync_fullproduct.py دژاوو. POS.Item
(+ POS.ItemSalePrice برایِ قیمت، POS.ItemOpening برایِ موجودی،
POS.ItemGroupItem برایِ دسته‌بندی) خونده می‌شه و به‌عنوانِ محصولِ
ووکامرس/پرستاشاپ ساخته/به‌روزرسانی می‌شه."""

from __future__ import annotations

from sync_app.core.scripts.sepidar.sepidar_common import get_sepidar_connection, load_sepidar_map, save_sepidar_map

_MAP_FILE = "sepidar_product_map.json"
_CATEGORY_MAP_FILE = "sepidar_category_map.json"

# POS.ItemSalePrice: DefaultPrice + Price1..Price10 — معادلِ Sel_Price..Sel_Price5ِ
# دژاوو، ولی با ۱۱ ستون (نه ۵) و بدونِ نامِ ویژه برایِ اولین لیستِ جایگزین
# (Price1 خودش وجود داره، برخلافِ دژاوو که "Sel_Price1" نداره).
_SEPIDAR_PRICE_COLUMNS = ["DefaultPrice"] + [f"Price{i}" for i in range(1, 11)]


def _sepidar_price_list_column_for_index(index: int | None) -> str:
    """نامِ ستونِ POS.ItemSalePrice مطابقِ شماره‌یِ لیستِ قیمتِ ۰-based
    (همون قراردادِ PRICE_LIST_INDEX/CATEGORY_PRICE_LIST_INDEXِ دژاوو —
    ۰ یعنی پیش‌فرض، ۱..۱۰ یعنی Price1..Price10)."""
    n = int(index or 0)
    if n <= 0:
        return "DefaultPrice"
    if n > 10:
        n = 10
    return f"Price{n}"


def _resolve_sepidar_row_price(price_columns: dict, price_col: str) -> float:
    """مثلِ resolve_article_priceِ دژاوو — اول ستونِ ترجیحی، اگه صفر/خالی
    بود به‌ترتیبِ بقیه‌یِ ستون‌ها (با اولویتِ DefaultPrice) fallback کن."""
    ordered = [price_col] + [c for c in _SEPIDAR_PRICE_COLUMNS if c != price_col]
    for name in ordered:
        val = (price_columns or {}).get(name)
        if val is not None and float(val or 0) > 0:
            return float(val)
    return 0.0


def _resolve_sepidar_item_price(item: dict, group_code: str, config: dict) -> float:
    """قیمتِ نهاییِ کالا برایِ سینک — بر اساسِ لیستِ قیمتِ resolve‌شده‌یِ
    این SKU/دسته (override رویِ محصول → دسته‌بندیِ ERP سپیدار → پیش‌فرضِ
    سراسری)، دقیقاً هم‌الگویِ resolve_article_price_columnِ دژاوو."""
    from sync_app.core.category_price_list import resolve_price_list_index

    index = resolve_price_list_index(item.get("sku") or "", group_code, config)
    col = _sepidar_price_list_column_for_index(index)
    return _resolve_sepidar_row_price(item.get("_price_columns"), col)


def fetch_site_products(config: dict | None = None) -> list[dict]:
    """[{id, sku, name, regular_price, categories:[{id}], type, status}]."""
    from sync_app.core.integrations.commerce_provider import is_prestashop

    config = config or {}
    if is_prestashop(config):
        from sync_app.core.ps_sync_helper import ps_list_products

        return ps_list_products(config)

    from sync_app.core.integrations.commerce_provider import build_store_api
    from sync_app.core.wc_sync_helper import wc_parse_json

    wcapi = build_store_api(config)
    out: list[dict] = []
    page = 1
    while True:
        resp = wcapi.get(
            "products",
            params={
                "status": "publish", "per_page": 100, "page": page,
                "_fields": (
                    "id,sku,name,regular_price,price,categories,type,status,stock_quantity,"
                    "images,description,short_description"
                ),
            },
        )
        data = wc_parse_json(resp, "دریافتِ محصولاتِ سایت (سپیدار)")
        if not isinstance(data, list) or not data:
            break
        out.extend([r for r in data if isinstance(r, dict) and r.get("id")])
        if len(data) < 100:
            break
        page += 1
    return out


def _extract_price(row: dict) -> float:
    for key in ("regular_price", "price"):
        raw = row.get(key)
        try:
            if raw not in (None, ""):
                return float(raw)
        except (TypeError, ValueError):
            continue
    return 0.0


def fetch_products_for_display(config: dict | None = None) -> list[dict]:
    """لیستِ محصولاتِ سایت به‌شکلِ ردیف‌هایِ موردِ انتظارِ تبِ محصولات
    (`tab_products.py`’s `_apply_products_rows`) — برایِ سپیدار/دشت، جهتِ
    نمایش برعکسِ دژاووعه: محصولاتِ سایت خونده می‌شن (نه Article)، و وضعیتِ
    لینک یعنی «این SKU از قبل در سپیدار به‌عنوانِ Item ساخته شده یا نه»
    (از `sepidar_product_map.json`، نه product_woo_map.json)."""
    from sync_app.core.currency_helper import wc_total_to_erp_amount

    config = config or {}
    site_products = fetch_site_products(config)
    rows: list[dict] = []
    for row in site_products:
        if str(row.get("type") or "simple") != "simple":
            continue
        sku = str(row.get("sku") or "").strip()
        if not sku:
            continue
        stock_raw = row.get("stock_quantity")
        try:
            stock = int(stock_raw) if stock_raw is not None else 0
        except (TypeError, ValueError):
            stock = 0
        # tab_products.py’s _apply_products_rows همیشه انتظار داره price در
        # واحدِ ریال/ERP باشه (بعداً خودش موقعِ نمایش، اگه پرچمِ تومان روشن
        # باشه، تقسیم بر ۱۰ می‌کنه) — چون این‌جا قیمت مستقیماً از سایت
        # میاد (نه از ERP)، با wc_total_to_erp_amount به همون قرارداد
        # تبدیلش می‌کنیم تا نمایشِ نهایی درست بمونه.
        rows.append({
            "sku": sku,
            "name": str(row.get("name") or sku).strip(),
            "price": wc_total_to_erp_amount(_extract_price(row), config),
            "stock": stock,
            "picture_blob": b"",
            "picture_path": "",
            "erp_images": [],
            "erp_image_count": 0,
            "is_variant": False,
        })
    return rows


def fetch_readiness_rows(config: dict | None = None) -> list[tuple]:
    """ردیف‌هایِ «آمادگیِ انتشار محصول» برایِ سپیدار/دشت (`tab_media_center.py`’s
    بخشِ ۵ و `tab_peecha_advisor.py`’s `_readiness_summary`) — برخلافِ دژاوو،
    منبعِ عکس/دسته‌بندی/توضیحات مستقیماً خودِ محصولِ سایته (چون سپیدار اصلاً
    عکس/توضیحات ذخیره نمی‌کنه)، و «همگام با ووکامرس» یعنی این SKU از قبل
    به‌عنوانِ POS.Item در سپیدار ساخته شده (`sepidar_product_map.json`)."""
    from sync_app.core.media_center import product_readiness

    config = config or {}
    product_map = load_sepidar_map(_MAP_FILE)
    site_products = fetch_site_products(config)

    rows: list[tuple] = []
    for row in site_products:
        if str(row.get("type") or "simple") != "simple":
            continue
        sku = str(row.get("sku") or "").strip()
        if not sku:
            continue
        name = str(row.get("name") or sku).strip()
        stock_raw = row.get("stock_quantity")
        try:
            stock = int(stock_raw) if stock_raw is not None else 0
        except (TypeError, ValueError):
            stock = 0
        description = str(row.get("description") or row.get("short_description") or "").strip()

        product = {
            "has_image": bool(row.get("images")),
            "has_category": bool(row.get("categories")),
            "price": _extract_price(row),
            "stock": stock,
            "description": description,
            "synced_to_woo": sku in product_map,
        }
        result = product_readiness(product)
        missing = [c.missing_label for c in result.checks if not c.ok]
        rows.append((sku, name, result.score, missing))
    rows.sort(key=lambda r: r[2])
    return rows


def fetch_sepidar_items(config: dict | None = None) -> list[dict]:
    """[{id, code, title, price}] — کالاهایِ موجود در POS.Item (+ DefaultPrice
    از POS.ItemSalePrice) — برایِ نمایشِ سمتِ سپیدار در تبِ «تطبیق»."""
    conn = get_sepidar_connection(config or {})
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT i.ItemID, i.Code, i.Title, sp.DefaultPrice "
            "FROM POS.Item i LEFT JOIN POS.ItemSalePrice sp ON sp.ItemRef = i.ItemID"
        )
        rows = cursor.fetchall()
    finally:
        conn.close()
    return [
        {
            "id": int(r[0]),
            "code": str(r[1] or "").strip(),
            "title": str(r[2] or "").strip(),
            "price": float(r[3]) if r[3] is not None else 0.0,
        }
        for r in rows
    ]


def _expand_sepidar_groups_with_descendants(selected_ids, groups: list[dict]) -> set[str]:
    """برخلافِ فازِ ۱ (که برایِ پوشِ دسته‌بندی والدها رو بالا می‌رفت)، این‌جا
    برعکسه — اگه کاربر یک گروهِ بالادستی رو تیک بزنه، همه‌یِ زیرگروه‌هاش
    هم باید شاملِ محصولات بشن (مثلِ A_Code LIKE 'group%'ِ دژاوو که همه‌یِ
    زیرکدها رو خودکار می‌گیره). گاردِ چرخه: با مجموعه‌یِ نتیجه."""
    by_id = {str(g["id"]): g for g in groups}
    children_map: dict[str, list[str]] = {}
    for gid, g in by_id.items():
        parent_ref = g.get("parent_ref")
        parent_key = str(parent_ref) if parent_ref is not None else None
        if parent_key and parent_key in by_id and parent_key != gid:
            children_map.setdefault(parent_key, []).append(gid)

    result: set[str] = set()
    stack = [str(s).strip() for s in selected_ids if str(s).strip() in by_id]
    while stack:
        gid = stack.pop()
        if gid in result:
            continue
        result.add(gid)
        stack.extend(children_map.get(gid, []))
    return result


def fetch_sepidar_products_for_sync(config: dict | None = None, selected_group_ids=None) -> list[dict]:
    """آیتم‌هایِ POS.Item (+ قیمت/موجودی/گروه) — معادلِ
    `_fetch_products_from_sql`ِ دژاوو، برایِ نمایش/ارسالِ سپیدار. اگه
    `selected_group_ids` داده بشه (بعدِ `_expand_sepidar_groups_with_descendants`)،
    فقط آیتم‌هایی که `ItemGroupRef`شون تو اون مجموعه‌ست برمی‌گردن."""
    conn = get_sepidar_connection(config or {})
    try:
        cursor = conn.cursor()
        price_cols_sql = ", ".join(f"sp.{c}" for c in _SEPIDAR_PRICE_COLUMNS)
        cursor.execute(
            f"SELECT i.ItemID, i.Code, i.Title, i.Description, {price_cols_sql} "
            "FROM POS.Item i LEFT JOIN POS.ItemSalePrice sp ON sp.ItemRef = i.ItemID"
        )
        item_rows = cursor.fetchall()

        # چند ردیف به‌ازایِ هر کالا ممکنه (چند انبار/دوره‌یِ مالی) — باید جمع بشه
        cursor.execute(
            "SELECT ItemRef, SUM(CAST(ISNULL(Quantity, 0) AS BIGINT)) FROM POS.ItemOpening GROUP BY ItemRef"
        )
        stock_by_item = {int(r[0]): int(r[1] or 0) for r in cursor.fetchall()}

        # اولین SELECT از این جدول — تا حالا فقط INSERT داشت
        cursor.execute("SELECT ItemRef, ItemGroupRef FROM POS.ItemGroupItem")
        group_by_item: dict[int, int] = {}
        for r in cursor.fetchall():
            if r[0] is not None and r[1] is not None:
                group_by_item[int(r[0])] = int(r[1])

        # POS.ItemImage — یه کالا می‌تونه چند تصویر داشته باشه (بدونِ ستونِ
        # مسیر/path، فقط varbinary خام)؛ معادلِ HLOpictures دژاوو.
        images_by_item: dict[int, list[tuple[int, bytes]]] = {}
        try:
            cursor.execute(
                "SELECT ItemImageID, ItemRef, Image FROM POS.ItemImage ORDER BY ItemRef, ItemImageID"
            )
            for r in cursor.fetchall():
                if r[1] is None or not r[2]:
                    continue
                images_by_item.setdefault(int(r[1]), []).append((int(r[0] or 0), bytes(r[2])))
        except Exception:
            images_by_item = {}
    finally:
        conn.close()

    rows: list[dict] = []
    for r in item_rows:
        item_id = int(r[0])
        item_group_id = group_by_item.get(item_id)
        if selected_group_ids is not None:
            if item_group_id is None or str(item_group_id) not in selected_group_ids:
                continue
        erp_images = [(blob, "") for _image_id, blob in images_by_item.get(item_id, [])]
        first_blob = erp_images[0][0] if erp_images else b""
        price_columns = {
            col: (float(r[4 + i]) if r[4 + i] is not None else 0.0)
            for i, col in enumerate(_SEPIDAR_PRICE_COLUMNS)
        }
        rows.append({
            "sku": str(r[1] or "").strip(),
            "name": str(r[2] or "").strip(),
            "description": str(r[3] or "").strip(),
            "price": price_columns["DefaultPrice"],
            "_price_columns": price_columns,
            "stock": stock_by_item.get(item_id, 0),
            "picture_blob": first_blob,
            "picture_path": "",
            "erp_images": erp_images,
            "erp_image_count": len(erp_images),
            "is_variant": False,
            "_item_id": item_id,
            "_item_group_id": item_group_id,
        })
    return rows


def fetch_sepidar_item_images(config: dict | None = None, item_ids=None) -> dict:
    """{item_id: [(item_image_id, blob, "")]} — پیش‌واکشیِ تصاویرِ POS.ItemImage
    برایِ پوشِ واقعیِ تصویر حینِ سینک (نه فقط نمایش/آپلودِ دستیِ تبِ
    محصولات که fetch_sepidar_products_for_sync پوششش می‌ده) — هم‌الگویِ
    پیش‌واکشیِ HLOpictures در sync_fullproduct.py. item_ids: اگه داده
    بشه، فقط تصاویرِ همون کالاها واکشی می‌شن."""
    conn = get_sepidar_connection(config or {})
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT ItemRef, ItemImageID, Image FROM POS.ItemImage ORDER BY ItemRef, ItemImageID")
        rows = cursor.fetchall()
    finally:
        conn.close()

    out: dict[int, list[tuple]] = {}
    for r in rows:
        if r[0] is None or r[1] is None or not r[2]:
            continue
        item_id = int(r[0])
        if item_ids is not None and item_id not in item_ids:
            continue
        out.setdefault(item_id, []).append((int(r[1]), bytes(r[2]), ""))
    return out


def _resolve_existing_sepidar_product_id(wcapi, sku: str, product_map: dict):
    """معادلِ محلیِ resolve_existing_product_id دژاوو — عمداً reuse نشده،
    چون اون تابع داخلش save_product_woo_map (فایلِ دژاوو) رو صدا می‌زنه؛
    این‌جا فقط توابعِ بی‌اثر (بررسیِ وضعیت/هویت/جستجویِ SKU) reuse می‌شن و
    ذخیره فقط یک‌بار توسطِ خودِ صداکننده (رویِ sepidar_product_map.json)
    انجام می‌شه.

    مثلِ دژاوو، شناسه‌یِ ذخیره‌شده فقط وقتی استفاده می‌شه که هنوز همون
    محصول باشه (SKUِ یکسان یا تطبیقِ دستیِ معتبر) — بعد از ریستِ سایت
    شناسه‌ها به محصولاتِ دیگه می‌رسن و بدونِ این چک، اطلاعاتِ یک کالا رویِ
    محصولِ دیگه نوشته می‌شد. خروجیِ سوم: SKUِ فعلیِ محصولِ سایت (برایِ اینکه
    صداکننده SKUِ یک محصولِ دستی‌لینک‌شده رو بازنویسی نکنه)."""
    from sync_app.core.product_woo_map_helper import (
        check_mapped_product_identity,
        fetch_product_state,
        find_product_by_sku,
        forget_product_site_state,
        _is_active_wc_product,
    )
    from sync_app.core.product_woo_map_meta import get_product_link_meta, record_product_link_fingerprint
    from sync_app.core.sync_utils import log

    sku = str(sku or "").strip()
    if not sku:
        return None, product_map, None

    link_meta = get_product_link_meta(sku)
    cached = product_map.get(sku)
    if cached:
        state, info = fetch_product_state(wcapi, int(cached))
        if state == "error":
            raise RuntimeError(
                f"بررسیِ محصولِ لینک‌شده‌یِ سایت (#{cached}) به‌خاطرِ خطایِ ارتباط ممکن نشد — "
                "این کالا این دور رد شد تا به‌اشتباه محصولِ تکراری ساخته یا رویِ محصولِ دیگری نوشته نشه."
            )
        if state == "ok" and _is_active_wc_product(info):
            ok, why = check_mapped_product_identity(sku, info, link_meta)
            if ok:
                site_sku = str(info.get("sku") or "").strip()
                if link_meta and link_meta.get("manual"):
                    record_product_link_fingerprint(
                        sku, int(info["id"]), wc_sku=site_sku, wc_created=info.get("date_created_gmt"),
                    )
                return int(info["id"]), product_map, site_sku
            else:
                from sync_app.core.structure_mismatch_override import get_site_variation_target

                if get_site_variation_target(sku) or str((info or {}).get("type") or "").strip() == "variable":
                    raise RuntimeError(
                        f"[{sku}] به محصول متغیر #{cached} وصل است. "
                        "کالای جدید ساخته نشد تا متغیرهای سایت دست‌نخورده بمانند."
                    )
                log.warning(
                    f"⚠️ [{sku}] لینکِ ذخیره‌شده به #{cached} دیگه معتبر نیست ({why}) — به اون محصول دست زده نمی‌شه."
                )
        product_map.pop(sku, None)
        # product_map=None: فایلِ نگاشتِ دژاوو لمس نمی‌شه؛ فقط لینکِ دستی/
        # سابقه‌یِ تصاویرِ محصولِ قبلی پاک می‌شه.
        forget_product_site_state(sku, None)

    from sync_app.core.site_sku_numbering import pick_site_sku, row_is_other_database

    _chosen, hit = pick_site_sku(sku, lambda candidate: find_product_by_sku(wcapi, candidate), row_is_other_database)
    from sync_app.core.site_ownership import site_id_is_foreign

    if hit and site_id_is_foreign("products", int(hit.get("id") or 0)):
        hit = None
    if hit and hit.get("id") and _is_active_wc_product(hit):
        from sync_app.core.product_woo_map_helper import fetch_product_by_id

        pid = int(hit["id"])
        full = fetch_product_by_id(wcapi, pid) or hit
        product_map[sku] = pid
        return pid, product_map, str(full.get("sku") or hit.get("sku") or "").strip()

    return None, product_map, None


def _resolve_sepidar_product_category(item_group_id, groups_by_id: dict, erp_to_wc_category: dict):
    """نزدیک‌ترین دسته‌بندیِ سینک‌شده برایِ گروهِ کالا — اگه خودِ گروه هنوز
    به سایت سینک نشده، زنجیره‌یِ والدها رو بالا می‌ره (رویِ نگاشتِ
    erp_to_wcِ فازِ ۱، سپیدار→سایت)."""
    from sync_app.core.scripts.sepidar.sepidar_categorysync import _ROOT_PARENT_REF

    if item_group_id is None:
        return None
    cur = str(item_group_id)
    seen: set[str] = set()
    depth = 0
    while cur in groups_by_id and cur not in seen and depth < 20:
        seen.add(cur)
        try:
            if int(cur) in erp_to_wc_category:
                return erp_to_wc_category[int(cur)]
        except (TypeError, ValueError):
            pass
        parent_ref = groups_by_id[cur].get("parent_ref")
        parent_key = str(parent_ref) if parent_ref is not None else None
        if parent_key is None or parent_key == str(_ROOT_PARENT_REF):
            break
        cur = parent_key
        depth += 1
    return None


def build_sepidar_products_sync_preview(config: dict | None = None) -> list:
    """معادلِ build_products_sync_previewِ دژاوو (product_sync_guard.py) —
    قبل از ارسالِ واقعی، به کاربر نشون می‌ده چی قراره سینک بشه."""
    from sync_app.core.currency_helper import erp_price_divisor
    from sync_app.core.product_sync_guard import ProductSyncPreviewRow
    from sync_app.core.scripts.sepidar.sepidar_categorysync import (
        fetch_sepidar_item_groups,
        _reconcile_sepidar_category_map,
    )

    config = config or {}
    price_div = erp_price_divisor(config)
    selected = [str(g).strip() for g in config.get("SEPIDAR_SELECTED_GROUPS", []) if str(g).strip()]
    if not selected:
        return []

    groups = fetch_sepidar_item_groups(config)
    scope_ids = _expand_sepidar_groups_with_descendants(selected, groups)
    items = fetch_sepidar_products_for_sync(config, selected_group_ids=scope_ids)
    if not items:
        return []

    groups_by_id = {str(g["id"]): g for g in groups}
    erp_to_wc_category = _reconcile_sepidar_category_map(config)
    product_map = load_sepidar_map(_MAP_FILE)
    disabled = set(config.get("DISABLED_PRODUCT_SKUS") or [])

    previews = []
    for item in items:
        sku = item["sku"]
        if not sku or sku in disabled:
            continue
        wc_id = int(product_map.get(sku) or 0) or None
        wc_cat_id = _resolve_sepidar_product_category(item.get("_item_group_id"), groups_by_id, erp_to_wc_category)
        group_code = str(item.get("_item_group_id") or "")
        price = _resolve_sepidar_item_price(item, group_code, config)
        # مثلِ build_products_sync_previewِ دژاوو: قیمتِ نمایشی به واحدِ
        # سایته (تومان/ریال)، نه ریالِ خامِ ERP — وگرنه پیش‌نمایش ۱۰برابرِ
        # چیزی که واقعاً ارسال می‌شه نشون می‌داد.
        site_price = price / price_div if price > 0 else 0
        notes = []
        if not wc_id:
            notes.append("هنوز در نگاشتِ سپیدار ثبت نشده — ممکن است با SKU در سایت پیدا شود یا محصول جدید ساخته شود")
        previews.append(
            ProductSyncPreviewRow(
                erp_sku=sku,
                erp_name=item["name"] or sku,
                price=str(int(site_price)) if site_price else "0",
                stock=item["stock"],
                category_label=str(wc_cat_id) if wc_cat_id else "—",
                wc_id=wc_id,
                wc_label=f"Woo #{wc_id}" if wc_id else "",
                manual_link=False,
                notes=notes,
            )
        )
    return previews


def _apply_sepidar_site_variation_override(
    wcapi, config, sku, target, site_price, stock, stock_mode, *, ps_mode: bool,
) -> None:
    """این SKU در سپیدار یه کالایِ ساده‌ی مستقله، ولی طبقِ override دستیِ
    کاربر (تبِ «تطبیقِ ساختاری») در واقع یه واریانتِ یه محصولِ متغیرِ سایته
    — پس به‌جایِ ساختن/به‌روزرسانیِ یه محصولِ جدا، فقط قیمت/موجودیِ همون
    واریانتِ شناخته‌شده رویِ سایت آپدیت می‌شه. عیناً هم‌الگویِ
    _apply_site_variation_overrideِ دژاوو (sync_fullproduct.py) — قبلِ این
    فیکس، sync_products_from_erp اصلاً این overrideِ رو چک نمی‌کرد و برایِ
    این SKUها یه محصولِ مستقلِ جدا می‌ساخت/آپدیت می‌کرد."""
    from sync_app.core.stock_mode import apply_stock_mode_to_payload
    from sync_app.core.sync_utils import log

    from sync_app.core.field_sync_config import is_field_enabled

    parent_id = int(target["parent_product_id"])
    variation_id = int(target["variation_id"])
    price_str = str(int(site_price)) if site_price else "0"
    sync_price = is_field_enabled(config, "SYNC_FIELD_VARIATION_PRICE")
    sync_stock = is_field_enabled(config, "SYNC_FIELD_VARIATION_STOCK")
    if not sync_price and not sync_stock:
        log.info(f"ℹ️ [{sku}] هر دو فیلدِ «قیمت» و «موجودیِ متغیر» خاموشن — چیزی برایِ این واریانت ارسال نشد.")
        return

    if ps_mode:
        from sync_app.core.ps_sync_helper import ps_get_product, ps_set_stock_quantity
        from sync_app.core.ps_variation_helper import ps_update_combination

        parent = ps_get_product(config, parent_id)
        if not parent:
            log.error(f"❌ [{sku}] محصولِ والدِ سایت #{parent_id} (طبقِ override) پیدا نشد — به‌روزرسانی رد شد.")
            return
        try:
            base_price = float(parent.get("regular_price") or 0)
        except (TypeError, ValueError):
            base_price = 0.0
        if sync_price:
            price_impact = float(site_price or 0) - base_price
            ps_update_combination(config, variation_id, price_impact=price_impact)

        stock_payload = apply_stock_mode_to_payload({}, stock_mode, stock) if sync_stock else None
        if stock_payload is None:
            pass
        elif stock_payload.get("manage_stock"):
            qty = int(stock_payload.get("stock_quantity") or 0)
            out_of_stock = 1 if qty <= 0 else 0
            ps_set_stock_quantity(config, parent_id, qty, product_attribute_id=variation_id, out_of_stock=out_of_stock)
        elif stock_payload.get("stock_status") == "instock":
            ps_set_stock_quantity(config, parent_id, 9999, product_attribute_id=variation_id, out_of_stock=0)
        else:
            ps_set_stock_quantity(config, parent_id, 0, product_attribute_id=variation_id, out_of_stock=1)
    else:
        patch = {"regular_price": price_str} if sync_price else {}
        if sync_stock:
            apply_stock_mode_to_payload(patch, stock_mode, stock)
        wcapi.put(f"products/{parent_id}/variations/{variation_id}", patch)

    log.info(
        f"🔀 [{sku}] بر اساسِ override دستی، به‌عنوانِ واریانتِ #{variation_id} از محصولِ #{parent_id} "
        "سایت به‌روزرسانی شد (نه محصولِ مستقل)."
    )


def sync_products_from_erp(config: dict | None = None) -> dict:
    """POS.Item → محصولِ سایت. جهتِ درستِ ERP→سایت (مثلِ
    sync_fullproduct.mainِ دژاوو). خروجی: {"ok","failed","failed_skus",
    "total"} — سازگار با tab_products.py’s _products_sync_done بدونِ
    تغییر. بدونِ ThreadPoolExecutor/کشِ hashِ دژاوو (سادگیِ فازِ ۲؛
    می‌تونه فازِ بعدی بهینه بشه)."""
    from sync_app.core.integrations.commerce_provider import build_store_api, is_prestashop
    from sync_app.core.scripts.sepidar.sepidar_categorysync import (
        fetch_sepidar_item_groups,
        _reconcile_sepidar_category_map,
    )
    from sync_app.core.sync_utils import log

    config = config or {}
    selected = [str(g).strip() for g in config.get("SEPIDAR_SELECTED_GROUPS", []) if str(g).strip()]
    if not selected:
        return {"ok": 0, "failed": 0, "failed_skus": [], "total": 0}

    groups = fetch_sepidar_item_groups(config)
    scope_ids = _expand_sepidar_groups_with_descendants(selected, groups)
    items = fetch_sepidar_products_for_sync(config, selected_group_ids=scope_ids)
    if not items:
        log.info("ℹ️ هیچ کالایی در گروه‌هایِ انتخاب‌شده‌یِ سپیدار یافت نشد.")
        return {"ok": 0, "failed": 0, "failed_skus": [], "total": 0}

    groups_by_id = {str(g["id"]): g for g in groups}
    erp_to_wc_category = _reconcile_sepidar_category_map(config)
    product_map = load_sepidar_map(_MAP_FILE)
    wcapi = build_store_api(config)
    disabled = set(config.get("DISABLED_PRODUCT_SKUS") or [])
    ps_mode = is_prestashop(config)

    item_ids_in_scope = {it["_item_id"] for it in items if it.get("_item_id") is not None}
    images_by_item = fetch_sepidar_item_images(config, item_ids=item_ids_in_scope) if item_ids_in_scope else {}

    from sync_app.core.article_price import apply_price_markup
    from sync_app.core.currency_helper import erp_price_divisor
    from sync_app.core.stock_mode import resolve_stock_mode, apply_stock_mode_to_payload

    price_div = erp_price_divisor(config)
    from sync_app.core.scripts.sync_fullproduct import (
        _sync_product_images_if_needed,
        _sync_product_images_if_needed_ps,
    )

    from sync_app.core.structure_mismatch_override import get_site_variation_target

    ok = 0
    failed_skus: list[str] = []

    for item in items:
        sku = item["sku"]
        if not sku or sku in disabled:
            continue
        try:
            site_variation_target = get_site_variation_target(sku)
            if site_variation_target:
                # این SKU در سپیدار یه کالایِ ساده‌ی مستقله، ولی طبقِ تطبیقِ
                # دستیِ کاربر (تبِ «تطبیقِ ساختاری») در واقع یه واریانتِ یه
                # محصولِ متغیرِ سایته — نه محصولِ جدا. کاملاً از مسیرِ عادیِ
                # ساخت/به‌روزرسانیِ محصول رد می‌شیم.
                from sync_app.core.structure_mismatch_override import verify_site_variation_target

                target_ok, target_why = verify_site_variation_target(wcapi, config, site_variation_target)
                if not target_ok:
                    raise RuntimeError(
                        f"تطبیقِ ساختاری دیگه معتبر نیست ({target_why}) — هیچ چیزی رویِ سایت نوشته نشد؛ "
                        "لطفاً در تبِ «تطبیقِ ساختاری» دوباره لینکش کنید."
                    )
                group_code = str(item.get("_item_group_id") or "")
                raw_price = _resolve_sepidar_item_price(item, group_code, config)
                price = apply_price_markup(raw_price, config, is_sale=False, sku=sku)
                site_price = price / price_div if price > 0 else 0
                stock_mode = resolve_stock_mode(sku, group_code, config)
                _apply_sepidar_site_variation_override(
                    wcapi, config, sku, site_variation_target, site_price,
                    int(item["stock"]), stock_mode, ps_mode=ps_mode,
                )
                ok += 1
                continue

            existing_id, product_map, existing_site_sku = _resolve_existing_sepidar_product_id(wcapi, sku, product_map)
            wc_cat_id = _resolve_sepidar_product_category(item.get("_item_group_id"), groups_by_id, erp_to_wc_category)
            group_code = str(item.get("_item_group_id") or "")
            raw_price = _resolve_sepidar_item_price(item, group_code, config)
            price = apply_price_markup(raw_price, config, is_sale=False, sku=sku)
            # قیمتِ POS.Item همیشه به ریاله (مثلِ Article دژاوو) — باید مثلِ
            # sync_fullproduct.py قبل از ارسال به سایت به واحدِ سایت
            # (تومان/ریال طبقِ WC_CURRENCY_IS_TOMAN) تبدیل بشه، وگرنه رویِ
            # سایتِ تومانی ۱۰برابرِ واقعی ثبت می‌شه.
            site_price = price / price_div if price > 0 else 0
            payload = {
                "name": item["name"] or sku,
                "sku": sku,
                "regular_price": str(int(site_price)) if site_price else "0",
                "status": "publish",
            }
            description = str(item.get("description") or "").strip()
            if description:
                payload["description"] = description
            stock_mode = resolve_stock_mode(sku, group_code, config)
            apply_stock_mode_to_payload(payload, stock_mode, int(item["stock"]))
            if wc_cat_id:
                payload["categories"] = [{"id": int(wc_cat_id)}]

            # تیک‌هایِ «فیلدهایِ همگام‌سازی» (تنظیمات) — قبلاً برایِ سپیدار/دشت
            # اصلاً بررسی نمی‌شد و نام/قیمت/موجودی همیشه بازنویسی می‌شد.
            from sync_app.core.scripts.sync_fullproduct import _apply_field_sync_config
            from sync_app.core.field_sync_config import is_field_enabled

            payload = _apply_field_sync_config(payload, config, is_create=not existing_id)
            if existing_id and not is_field_enabled(config, "SYNC_FIELD_PRODUCT_STOCK"):
                for key in ("manage_stock", "stock_quantity", "stock_status"):
                    payload.pop(key, None)

            if existing_id:
                from sync_app.core.sync_utils import site_sku_matches_erp

                if existing_site_sku is not None and not site_sku_matches_erp(existing_site_sku, sku):
                    # تطبیقِ دستی به محصولی با SKUِ متفاوت — SKUِ خودِ سایت دست
                    # نمی‌خوره (همون قراردادِ دژاوو در _upsert_wc_product).
                    payload.pop("sku", None)
            from sync_app.core.sync_utils import apply_source_product_identity

            payload = apply_source_product_identity(payload, sku, config)
            from sync_app.core.site_sku_numbering import (
                attach_erp_sku_meta,
                collision_index,
                pick_site_sku,
                row_is_other_database,
            )
            from sync_app.core.sync_utils import stamp_payload_source_database
            from sync_app.core.product_woo_map_helper import find_product_by_sku

            payload = stamp_payload_source_database(payload, config)
            payload = attach_erp_sku_meta(payload, sku)
            if existing_id:
                if collision_index(str(existing_site_sku or ""), sku) is not None:
                    payload["sku"] = existing_site_sku
                wcapi.put(f"products/{existing_id}", payload)
                new_id = existing_id
            else:
                site_sku, _owned = pick_site_sku(
                    sku, lambda candidate: find_product_by_sku(wcapi, candidate), row_is_other_database,
                )
                if site_sku:
                    payload["sku"] = site_sku
                resp = wcapi.post("products", payload)
                data = resp.json() if hasattr(resp, "json") else None
                new_id = data.get("id") if isinstance(data, dict) else None
                if not new_id:
                    raise RuntimeError(f"ایجادِ محصول ناموفق: {data}")
                from sync_app.core.erp_image_helper import forget_transferred_images

                forget_transferred_images(sku, "prestashop" if ps_mode else "woocommerce")

            product_map[sku] = int(new_id)

            erp_rows = images_by_item.get(item.get("_item_id")) or []
            erp_images = [(image_id, blob, "") for image_id, blob in erp_rows]
            if erp_images:
                if ps_mode:
                    _sync_product_images_if_needed_ps(config, sku, new_id, erp_images)
                else:
                    _sync_product_images_if_needed(wcapi, sku, new_id, {}, erp_images, config)

            ok += 1
        except Exception as exc:
            log.error(f"❌ خطا در سینکِ محصولِ '{sku}': {exc}")
            failed_skus.append(sku)

    save_sepidar_map(_MAP_FILE, product_map)
    attempted_total = sum(1 for it in items if it.get("sku") and it["sku"] not in disabled)
    log.info(f"✅ محصولِ سپیدار (ERP→سایت): {ok} از {attempted_total} سینک شد.")
    return {"ok": ok, "failed": len(failed_skus), "failed_skus": failed_skus, "total": attempted_total}


def main(config: dict | None = None) -> dict:
    from sync_app.core.secure_config_loader import load_secure_config

    cfg = config or load_secure_config(None) or {}
    return sync_products_from_erp(cfg)


if __name__ == "__main__":
    main()
