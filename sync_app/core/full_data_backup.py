"""خروجی/بازگردانیِ کاملِ پوشهٔ دادهٔ برنامه (تنظیمات رمزنگاری‌شده + کلیدِ
رمزگشایی + همهٔ فایل‌هایِ لینکِ تطبیقِ همهٔ سایت‌ها/پروفایل‌ها).

بکاپِ موجودِ تنظیمات (secure_config_loader.py) و بازیابیِ scope سایت
(site_scope_recovery.py) هر دو فقط **داخلِ همین پوشه‌یِ دادهٔ برنامه**
کار می‌کنن — یعنی اگه کلِ این پوشه (نه فقط برنامه) پاک بشه (فرمت/ریستِ
ویندوز، تعویضِ سیستم، حذفِ کاملِ AppData)، هیچ‌کدومشون کمکی نمی‌کنن،
چون خودشون هم همون‌جا بودن.

این ماژول کلِ پوشه رو در یک فایلِ zip می‌ریزه که کاربر خودش بیرون از
سیستم (فلش/ابر) نگه می‌داره، و یک مسیرِ بازگردانی هم داره.

⚠️ فایلِ خروجی شاملِ sync_key.key است — یعنی هرکسی این فایل رو داشته
باشه می‌تونه secure_config.bin (رمزِ دیتابیس، کلیدهایِ API فروشگاه،
کلیدِ لایسنس) رو رمزگشایی کنه. این فایل هیچ‌وقت نباید جایِ عمومی/غیرِامن
آپلود بشه."""

from __future__ import annotations

import json
import os
import shutil
import time
import zipfile

_EXCLUDED_SUFFIXES = (".log",)
_EXCLUDED_DIR_NAMES = {"__pycache__"}
_EXCLUDED_PREFIX = "_pre_restore_backup_"
_MARKER_NAME = "peecha-backup.json"


def _data_root() -> str:
    from sync_app.core.user_profile import data_root

    return data_root()


def _skip_dir(name: str) -> bool:
    return name in _EXCLUDED_DIR_NAMES or name.startswith(_EXCLUDED_PREFIX)


def _write_tree(zf: zipfile.ZipFile, root: str) -> tuple[int, int]:
    file_count = 0
    total_size = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not _skip_dir(d)]
        for fn in filenames:
            if fn.lower().endswith(_EXCLUDED_SUFFIXES) or fn == _MARKER_NAME:
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root)
            try:
                zf.write(full, rel.replace("\\", "/"))
                file_count += 1
                total_size += os.path.getsize(full)
            except OSError:
                continue
    return file_count, total_size


def _write_marker(zf: zipfile.ZipFile, payload: dict) -> None:
    zf.writestr(_MARKER_NAME, json.dumps(payload, ensure_ascii=False))


def read_backup_kind(src_zip_path: str) -> dict:
    """نوع فایل بکاپ: full یا profile. فایل‌های قدیمیِ بدون نشان، از روی مسیرها تشخیص داده می‌شوند."""
    with zipfile.ZipFile(src_zip_path, "r") as zf:
        names = [name.replace("\\", "/") for name in zf.namelist() if not name.endswith("/")]
        if _MARKER_NAME in names:
            try:
                data = json.loads(zf.read(_MARKER_NAME).decode("utf-8"))
            except Exception:
                data = {}
            if isinstance(data, dict) and data.get("kind") in ("full", "profile"):
                return data
        if any(name == "secure_config.bin" or name.startswith("sites/") for name in names):
            if not any(name.startswith("profiles/") or name.startswith("shared/") for name in names):
                return {"kind": "profile"}
    return {"kind": "full"}


def export_full_backup(dest_zip_path: str) -> dict:
    """کلِ پوشهٔ دادهٔ برنامه (همهٔ پروفایل‌ها/سایت‌ها) رو در یک zip می‌ریزه."""
    root = _data_root()
    if not os.path.isdir(root):
        raise RuntimeError("پوشهٔ دادهٔ برنامه پیدا نشد.")

    with zipfile.ZipFile(dest_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        _write_marker(zf, {"kind": "full"})
        file_count, total_size = _write_tree(zf, root)

    return {"file_count": file_count, "total_size": total_size, "path": dest_zip_path, "kind": "full"}


def export_profile_backup(dest_zip_path: str, profile_id: str | None = None) -> dict:
    """فقط پوشهٔ یک پروفایل. لایسنس و پروفایل‌های دیگر داخلش نیستند."""
    from sync_app.core.user_profile import get_current_profile_id, profile_dir, sanitize_profile_id

    pid = sanitize_profile_id(profile_id or get_current_profile_id() or "default")
    folder = profile_dir(pid)
    if not os.path.isdir(folder):
        raise RuntimeError(f"پوشهٔ پروفایل «{pid}» پیدا نشد.")
    with zipfile.ZipFile(dest_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        _write_marker(zf, {"kind": "profile", "profile_id": pid})
        file_count, total_size = _write_tree(zf, folder)
    return {
        "file_count": file_count,
        "total_size": total_size,
        "path": dest_zip_path,
        "kind": "profile",
        "profile_id": pid,
    }


def _safe_extract_path(root: str, member_name: str) -> str | None:
    """گاردِ zip-slip — مسیری که بعدِ join از زیرِ root بیرون بزنه رد می‌شه."""
    if not member_name:
        return None
    target = os.path.normpath(os.path.join(root, member_name))
    root_norm = os.path.normpath(root)
    if target != root_norm and not target.startswith(root_norm + os.sep):
        return None
    return target


def import_full_backup(src_zip_path: str) -> dict:
    """محتوایِ zip رو رویِ پوشهٔ دادهٔ فعلی اکسترکت می‌کنه (رونویسی) —
    قبلش از هر چیزی که الان هست یک بکاپِ کامل می‌گیره."""
    kind = read_backup_kind(src_zip_path)
    if kind.get("kind") == "profile":
        raise RuntimeError(
            "این فایل بکاپ یک پروفایل است. از «بازگردانی این پروفایل» استفاده کنید."
        )
    root = _data_root()
    os.makedirs(root, exist_ok=True)

    existing_files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(_EXCLUDED_PREFIX)]
        for fn in filenames:
            existing_files.append(os.path.join(dirpath, fn))

    backup_dir = None
    if existing_files:
        backup_dir = os.path.join(root, f"{_EXCLUDED_PREFIX}{int(time.time())}")
        for full in existing_files:
            rel = os.path.relpath(full, root)
            dest = os.path.join(backup_dir, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            try:
                shutil.copy2(full, dest)
            except OSError:
                continue

    extracted = 0
    with zipfile.ZipFile(src_zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir() or member.filename.replace("\\", "/").endswith(_MARKER_NAME):
                continue
            target = _safe_extract_path(root, member.filename)
            if not target:
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            extracted += 1

    return {"extracted": extracted, "backup_dir": backup_dir, "root": root, "kind": "full"}


def import_profile_backup(src_zip_path: str, profile_id: str | None = None) -> dict:
    """فقط همان پروفایل جایگزین می‌شود. بقیهٔ پروفایل‌ها و لایسنس دست نمی‌خورند."""
    from sync_app.core.user_profile import profile_dir, sanitize_profile_id

    kind = read_backup_kind(src_zip_path)
    if kind.get("kind") != "profile":
        raise RuntimeError(
            "این فایل بکاپ همهٔ پروفایل‌هاست. از «بازگردانی کامل» استفاده کنید."
        )
    pid = sanitize_profile_id(profile_id or kind.get("profile_id") or "default")
    target = profile_dir(pid)
    os.makedirs(target, exist_ok=True)
    snapshot = ""
    if any(os.scandir(target)):
        snapshot = os.path.join(_data_root(), f"{_EXCLUDED_PREFIX}{pid}_{int(time.time())}")
        _copy_tree(target, snapshot)
        _remove_profile_payload(target)
    extracted = 0
    with zipfile.ZipFile(src_zip_path, "r") as zf:
        for member in zf.infolist():
            name = member.filename.replace("\\", "/")
            if member.is_dir() or name.endswith(_MARKER_NAME) or name.startswith(".."):
                continue
            dest = _safe_extract_path(target, name)
            if not dest:
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with zf.open(member) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            extracted += 1
    return {"extracted": extracted, "backup_dir": snapshot, "profile_id": pid, "kind": "profile"}


def _copy_tree(src: str, dst: str) -> None:
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = [name for name in dirnames if not _skip_dir(name)]
        rel = os.path.relpath(dirpath, src)
        out_dir = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(out_dir, exist_ok=True)
        for fn in filenames:
            try:
                shutil.copy2(os.path.join(dirpath, fn), os.path.join(out_dir, fn))
            except OSError:
                continue


def _remove_profile_payload(folder: str) -> None:
    """فایل‌های دادهٔ پروفایل پاک می‌شوند. لاگِ بازِ برنامه می‌ماند."""
    for dirpath, dirnames, filenames in os.walk(folder, topdown=False):
        for fn in filenames:
            if fn.lower().endswith(_EXCLUDED_SUFFIXES):
                continue
            try:
                os.remove(os.path.join(dirpath, fn))
            except OSError:
                continue
        if os.path.normpath(dirpath) == os.path.normpath(folder):
            continue
        try:
            if not os.listdir(dirpath):
                os.rmdir(dirpath)
        except OSError:
            pass
