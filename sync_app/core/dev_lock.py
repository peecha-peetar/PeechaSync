"""
قفل «ویرایش» برای تب‌های حساس (تنظیمات، فعال‌سازی، همگام‌سازی خودکار) —
این تب‌ها به‌طور پیش‌فرض فقط‌خواندنی هستن و فقط با یک رمز دوم (که فقط
توسعه‌دهنده می‌دونه) قابل ویرایش می‌شن. رمز به‌صورت هش‌شده (نه متن ساده) در پوشهٔ مشترک برنامه ذخیره می‌شه،
نه داخل تنظیمات یک پروفایل، تا با عوض شدن یا پاک شدن پروفایل از بین نرود.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets

DEV_LOCK_HASH_KEY = "DEV_LOCK_PASSWORD_HASH"
DEV_LOCK_SALT_KEY = "DEV_LOCK_PASSWORD_SALT"

# رمزِ مادر — یکسان رویِ همه‌یِ نصب‌ها (نه مخصوصِ یک مشتری)، برایِ وقتی
# کاربر رمزِ دومِ خودش رو فراموش کرده و پشتیبانی (تلفنی/ریموت) باید
# بتونه رمزِ تازه براش بسازه، بدونِ نیاز به دسترسیِ فیزیکی (که
# emergency-reset با کلیدِ ترکیبی لازم داره). فقط هشِ SHA-256 ذخیره
# می‌شه (نه خودِ رمز) تا خواندنِ ساده‌یِ کدِ منبع رمز رو فاش نکنه.
_MASTER_PASSWORD_SHA256 = "f1d400d11c39681b31f3766db00fa7f58b9a27b7b8a23ab1f66774a791b94994"


def _hash_password(password: str, salt: str) -> str:
    return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()


def verify_master_password(password: str) -> bool:
    if not password:
        return False
    return hashlib.sha256(password.encode("utf-8")).hexdigest() == _MASTER_PASSWORD_SHA256


def _dev_lock_path() -> str:
    from sync_app.core.user_profile import shared_dir

    return os.path.join(shared_dir(), "dev_lock.json")


def _read_dev_lock_file() -> dict:
    path = _dev_lock_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_dev_lock_file(salt: str, password_hash: str) -> None:
    path = _dev_lock_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"salt": salt, "hash": password_hash}, handle, ensure_ascii=False)


def _dev_lock_record(config: dict | None = None) -> tuple[str, str]:
    """هش رمز دوم مال کل برنامه است. اگر فقط داخل تنظیمات یک پروفایل مانده باشد، به پوشهٔ مشترک منتقل می‌شود."""
    stored = _read_dev_lock_file()
    salt = str(stored.get("salt") or "")
    password_hash = str(stored.get("hash") or "")
    if password_hash:
        return salt, password_hash

    cfg = config
    if cfg is None:
        try:
            from sync_app.core.secure_config_loader import load_secure_config

            cfg = load_secure_config(None) or {}
        except Exception:
            cfg = {}
    salt = str((cfg or {}).get(DEV_LOCK_SALT_KEY) or "")
    password_hash = str((cfg or {}).get(DEV_LOCK_HASH_KEY) or "")
    if password_hash:
        _write_dev_lock_file(salt, password_hash)
    return salt, password_hash


def has_dev_password(config: dict | None = None) -> bool:
    _salt, password_hash = _dev_lock_record(config)
    return bool(password_hash)


def set_dev_password(password: str) -> None:
    salt = secrets.token_hex(16)
    _write_dev_lock_file(salt, _hash_password(password, salt))


def verify_dev_password(password: str, config: dict | None = None) -> bool:
    salt, expected = _dev_lock_record(config)
    if not expected or not password:
        return False
    return _hash_password(password, salt) == expected


def clear_dev_password() -> None:
    """پاک‌کردنِ کاملِ رمزِ دوم — دفعه‌ی بعد که ویرایش زده بشه، دوباره از
    کاربر یه رمزِ دومِ تازه خواسته می‌شه (همون مسیرِ اولین‌بار در
    prompt_unlock)."""
    path = _dev_lock_path()
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def apply_lock_state(root_widget, locked: bool, exclude_names: set | None = None) -> None:
    """
    همه‌ی ویجت‌های قابل‌ویرایشِ زیرمجموعه‌ی root_widget رو قفل/باز می‌کنه.
    دکمه‌ی خودِ «ویرایش/قفل» باید با setObjectName مشخص و تو exclude_names
    باشه تا خودش غیرفعال نشه.
    """
    from PyQt5.QtWidgets import (
        QLineEdit, QComboBox, QCheckBox, QSpinBox, QDoubleSpinBox,
        QTextEdit, QPlainTextEdit, QPushButton, QListWidget, QRadioButton,
    )

    exclude_names = exclude_names or set()
    editable_types = (
        QLineEdit, QComboBox, QCheckBox, QSpinBox, QDoubleSpinBox,
        QTextEdit, QPlainTextEdit, QPushButton, QListWidget, QRadioButton,
    )
    for widget in root_widget.findChildren(editable_types):
        if widget.objectName() in exclude_names:
            continue
        widget.setEnabled(not locked)


def prompt_unlock(parent, config: dict | None = None) -> bool:
    """
    یه دیالوگ رمز نشون می‌ده. اگه رمز دومی هنوز تنظیم نشده، اول از کاربر
    (توسعه‌دهنده) می‌خواد یکی بسازه. رمز واقعی هیچ‌وقت لاگ/نمایش داده نمی‌شه.
    خروجی: True یعنی باز شد.
    """
    from PyQt5.QtWidgets import QInputDialog, QLineEdit, QMessageBox
    from sync_app.core.secure_config_loader import load_secure_config

    cfg = config if config is not None else (load_secure_config(None) or {})

    if not has_dev_password(cfg):
        pw1, ok1 = QInputDialog.getText(
            parent, "ساخت رمز دوم (اولین بار)",
            "رمز دومی برای ویرایش تنظیمات حساس تعریف نشده.\n"
            "یک رمز جدید بسازید (این رمز فقط پیش خودتان بماند):",
            QLineEdit.Password,
        )
        if not ok1 or not pw1.strip():
            return False
        pw2, ok2 = QInputDialog.getText(
            parent, "تکرار رمز", "رمز را دوباره وارد کنید:", QLineEdit.Password,
        )
        if not ok2 or pw2 != pw1:
            QMessageBox.warning(parent, "عدم تطابق", "رمزها یکسان نبودند. دوباره تلاش کنید.")
            return False
        set_dev_password(pw1)
        QMessageBox.information(
            parent, "رمز ساخته شد",
            "رمز دوم ساخته و ذخیره شد. این رمز را جایی امن یادداشت کنید — "
            "بدون آن، ویرایش این بخش‌ها ممکن نخواهد بود.",
        )
        return True

    pw, ok = QInputDialog.getText(
        parent, "ورود رمز دوم", "برای ویرایش، رمز دوم را وارد کنید:", QLineEdit.Password,
    )
    if not ok:
        return False
    if verify_dev_password(pw, cfg):
        return True
    if verify_master_password(pw):
        return _reset_password_with_master(parent)
    QMessageBox.critical(parent, "رمز اشتباه", "رمز وارد شده درست نیست.")
    return False


def _reset_password_with_master(parent) -> bool:
    """بعدِ تاییدِ رمزِ مادر — رمزِ دومِ تازه رو دوبار می‌گیره و جایگزینِ
    رمزِ قبلی (هرچی بود) می‌کنه."""
    from PyQt5.QtWidgets import QInputDialog, QLineEdit, QMessageBox

    pw1, ok1 = QInputDialog.getText(
        parent, "ساختِ رمزِ دومِ تازه",
        "یک رمزِ دومِ تازه برایِ این دستگاه تعریف کنید:",
        QLineEdit.Password,
    )
    if not ok1 or not pw1.strip():
        return False
    pw2, ok2 = QInputDialog.getText(
        parent, "تکرارِ رمزِ تازه", "رمز را دوباره وارد کنید:", QLineEdit.Password,
    )
    if not ok2 or pw2 != pw1:
        QMessageBox.warning(parent, "عدم تطابق", "رمزها یکسان نبودند. دوباره تلاش کنید.")
        return False

    set_dev_password(pw1)
    QMessageBox.information(parent, "رمز بازنشانی شد", "رمزِ دومِ تازه ثبت و فعال شد.")
    return True


def prompt_change_password(parent, config: dict | None = None) -> bool:
    """رمزِ دومِ فعلی رو تأیید می‌کنه، بعد رمزِ جدید رو دوبار می‌گیره و
    جایگزین می‌کنه. خروجی: True یعنی با موفقیت عوض شد."""
    from PyQt5.QtWidgets import QInputDialog, QLineEdit, QMessageBox
    from sync_app.core.secure_config_loader import load_secure_config

    cfg = config if config is not None else (load_secure_config(None) or {})
    if not has_dev_password(cfg):
        QMessageBox.information(
            parent, "رمزی تنظیم نشده",
            "هنوز رمزِ دومی تعریف نشده — اول از دکمه‌ی «ویرایش» برایِ "
            "ساختنِ اولین رمز استفاده کنید.",
        )
        return False

    old_pw, ok0 = QInputDialog.getText(
        parent, "تأییدِ رمزِ فعلی", "رمزِ دومِ فعلیِ خود را وارد کنید:", QLineEdit.Password,
    )
    if not ok0:
        return False
    if not verify_dev_password(old_pw, cfg):
        QMessageBox.critical(parent, "رمز اشتباه", "رمزِ فعلی درست نیست.")
        return False

    pw1, ok1 = QInputDialog.getText(
        parent, "رمزِ دومِ جدید", "رمزِ دومِ جدید را وارد کنید:", QLineEdit.Password,
    )
    if not ok1 or not pw1.strip():
        return False
    pw2, ok2 = QInputDialog.getText(
        parent, "تکرارِ رمزِ جدید", "رمزِ جدید را دوباره وارد کنید:", QLineEdit.Password,
    )
    if not ok2 or pw2 != pw1:
        QMessageBox.warning(parent, "عدم تطابق", "رمزها یکسان نبودند. دوباره تلاش کنید.")
        return False

    set_dev_password(pw1)
    QMessageBox.information(parent, "رمز عوض شد", "رمزِ دوم با موفقیت تغییر کرد.")
    return True


def prompt_emergency_reset(parent) -> bool:
    """بازنشانیِ اضطراریِ رمزِ دوم — با کلیدِ ترکیبی صدا زده می‌شه، برایِ
    وقتی که رمزِ دوم فراموش شده. رمزِ فعلی رو کاملاً پاک می‌کنه؛ دفعه‌ی
    بعد که ویرایش زده بشه، از کاربر یه رمزِ دومِ تازه خواسته می‌شه.
    خروجی: True یعنی بازنشانی شد."""
    from PyQt5.QtWidgets import QMessageBox

    if not has_dev_password():
        QMessageBox.information(
            parent, "رمزی تنظیم نشده", "هنوز رمزِ دومی تعریف نشده — چیزی برای بازنشانی نیست.",
        )
        return False

    confirm = QMessageBox.question(
        parent,
        "بازنشانیِ اضطراریِ رمزِ دوم",
        "آیا مطمئنید می‌خواهید رمزِ دومِ فعلی (برایِ ویرایشِ تنظیماتِ حساس) "
        "کاملاً پاک شود؟\n\nدفعه‌ی بعد که خواستید ویرایش کنید، باید یک "
        "رمزِ دومِ تازه بسازید.",
        QMessageBox.Yes | QMessageBox.No,
        QMessageBox.No,
    )
    if confirm != QMessageBox.Yes:
        return False

    clear_dev_password()
    QMessageBox.information(
        parent, "بازنشانی شد",
        "رمزِ دوم پاک شد. دفعه‌ی بعد که دکمه‌ی «ویرایش» را بزنید، یک "
        "رمزِ دومِ تازه خواهید ساخت.",
    )
    return True
