"""Тестовый стенд: входы после заливки данных (ADR-085). Только на стенде.

    python manage.py stand export > accounts.json
    python manage.py stand prepare --source "прод" --accounts accounts.json
    python manage.py stand admin

Пульт (`deploy/seo stand`) заливает на стенд базу прода или ночную копию —
вместе с пользователями прода и их паролями. Поэтому после заливки:

- `export` (до заливки) — учётки, заведённые на стенде: у кого здесь есть
  пароль. Это `stand-admin` и те, кого администратор завёл коллегам;
- `prepare` (после заливки и `migrate`) — настоящие входы прода не работают:
  пароли сброшены, телефоны для кода отвязаны, сессии и блокировки правки
  стёрты; учётки из `export` возвращаются с паролями и ролями; `stand-admin` —
  с паролем из `STAND_ADMIN_PASSWORD`; в папке загрузок — отметка, откуда
  данные (плашка в шапке);
- `admin` — только `stand-admin` с паролем из `STAND_ADMIN_PASSWORD`: пульт зовёт
  её при смене пароля.

Вне стенда (`STAND` выключен) команда отказывается: на проде она стёрла бы все
входы.
"""

import json
import sys
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.contrib.auth.models import Group, Permission
from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils.crypto import get_random_string
from django_otp.plugins.otp_static.models import StaticDevice
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.workspace import roles
from apps.workspace.models import EditLock
from config.env import env_str
from config.stand import write_data_mark

ADMIN_USERNAME = "stand-admin"
_FIELDS = ("first_name", "last_name", "email", "is_active", "is_staff", "is_superuser")


class Command(BaseCommand):
    help = "Тестовый стенд: учётки до заливки данных и входы после неё (ADR-085)."

    def add_arguments(self, parser: CommandParser) -> None:
        sub = parser.add_subparsers(dest="step", required=True)
        sub.add_parser("export", help="учётки с паролем на стенде — JSON в stdout")
        prepare = sub.add_parser("prepare", help="входы после заливки данных")
        prepare.add_argument("--source", required=True, help="откуда данные — для плашки")
        prepare.add_argument("--accounts", help="файл от export; «-» — stdin")
        sub.add_parser("admin", help="stand-admin с паролем из STAND_ADMIN_PASSWORD")

    def handle(self, *args: Any, **options: Any) -> None:
        if not settings.STAND:
            raise CommandError("это не тестовый стенд (STAND выключен) — команда только для стенда")
        step = options["step"]
        if step == "export":
            json.dump(export_accounts(), self.stdout, ensure_ascii=False)
            self.stdout.write("")
        elif step == "prepare":
            accounts = _read_accounts(options.get("accounts"))
            stats = prepare(accounts, source=options["source"])
            self.stdout.write(
                f"Входы прода закрыты: {stats['closed']}; учёток стенда возвращено:"
                f" {stats['restored']}; вход администратора — {ADMIN_USERNAME}."
            )
        else:
            ensure_admin()
            self.stdout.write(f"Пароль {ADMIN_USERNAME} — из STAND_ADMIN_PASSWORD.")


def export_accounts() -> list[dict[str, Any]]:
    """Учётки, у которых на стенде есть пароль, — с ролью и особыми правами."""
    found = []
    for user in get_user_model().objects.order_by("pk").prefetch_related("groups"):
        if not user.has_usable_password():
            continue
        perms = user.user_permissions.select_related("content_type")
        found.append(
            {
                "username": user.get_username(),
                "password": user.password,
                **{name: getattr(user, name) for name in _FIELDS},
                "groups": sorted(group.name for group in user.groups.all()),
                "permissions": sorted(
                    f"{perm.content_type.app_label}.{perm.codename}" for perm in perms
                ),
            }
        )
    return found


def _read_accounts(path: str | None) -> list[dict[str, Any]]:
    if not path:
        return []
    try:
        if path == "-":
            text = sys.stdin.read()
        else:
            with open(path, encoding="utf-8") as file:
                text = file.read()
        value = json.loads(text or "[]")
    except (OSError, ValueError) as error:
        raise CommandError(f"не прочитать учётки стенда: {error}") from error
    if not isinstance(value, list):
        raise CommandError("учётки стенда — ожидается список")
    return value


@transaction.atomic
def prepare(accounts: list[dict[str, Any]], *, source: str) -> dict[str, int]:
    """Закрыть входы прода, вернуть учётки стенда и stand-admin, отметить данные."""
    users = get_user_model().objects
    Session.objects.all().delete()
    EditLock.objects.all().delete()
    TOTPDevice.objects.all().delete()
    StaticDevice.objects.all().delete()
    # Одна непригодная строка на всех: такой пароль не подходит ни к чему.
    closed = users.update(password=UNUSABLE_PASSWORD_PREFIX + get_random_string(40))
    for account in accounts:
        _restore(account)
    ensure_admin()
    write_data_mark(source)
    return {"closed": closed, "restored": len(accounts)}


def _restore(account: dict[str, Any]) -> None:
    username = str(account["username"])
    user, _ = get_user_model().objects.get_or_create(username=username)
    user.password = str(account["password"])
    for name in _FIELDS:
        if name in account:
            setattr(user, name, account[name])
    user.save()
    user.groups.set(Group.objects.filter(name__in=account.get("groups") or []))
    wanted = [str(item).split(".", 1) for item in account.get("permissions") or []]
    perms = [
        perm
        for perm in Permission.objects.select_related("content_type")
        if [perm.content_type.app_label, perm.codename] in wanted
    ]
    user.user_permissions.set(perms)


def ensure_admin() -> None:
    """stand-admin: администратор с паролем из STAND_ADMIN_PASSWORD."""
    password = env_str("STAND_ADMIN_PASSWORD")
    user, _ = get_user_model().objects.get_or_create(username=ADMIN_USERNAME)
    user.first_name = "Администратор стенда"
    user.is_active = True
    user.is_staff = True
    user.set_password(password)
    user.save()
    roles.set_role(user, roles.ADMIN)
