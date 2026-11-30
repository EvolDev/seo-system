"""Тестовый стенд (ADR-085): запрет задач, окно «здесь отключено», входы после заливки."""

import importlib
import json
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.core.management import CommandError, call_command
from django.test import Client
from django.urls import reverse
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.observability.models import TaskRun
from apps.placements.models import Placement, PlacementStatus
from apps.placements.tasks import check_indexation, collaborator_refresh
from apps.sites.models import Product, Site
from apps.workspace import roles
from config import stand
from config.settings import base

pytestmark = pytest.mark.django_db

UPLOADS_ONLY = frozenset({"upload_check", "upload_write"})
BATCH = reverse("admin:placements_placement_check_indexation_batch")
CHANGELIST = reverse("admin:placements_placement_changelist")
REFRESH = reverse("admin:collaborator_refresh")


@pytest.fixture
def placement() -> Placement:
    product = Product.objects.create(name="Convertio", domain="convertio.co")
    site = Site.objects.create(domain="example.com")
    return Placement.objects.create(
        site=site,
        product=product,
        status=PlacementStatus.PLACED,
        article_url="https://example.com/post",
    )


@pytest.fixture
def on_stand(settings: Any, tmp_path: Path) -> Any:
    settings.STAND = True
    settings.QUEUE_ALLOWED_TASKS = UPLOADS_ONLY
    settings.UPLOADS_DIR = tmp_path
    return settings


class TestAllowList:
    def test_everything_allowed_outside_stand(self) -> None:
        assert stand.allowed("check_indexation")
        stand.ensure_allowed("collaborator_refresh")

    def test_disabled_task_not_queued(self, on_stand: Any, placement: Placement) -> None:
        with pytest.raises(stand.TaskDisabled, match="тестовый стенд"):
            check_indexation.delay(placement.pk, manual=True)
        with pytest.raises(stand.TaskDisabled):
            check_indexation.delay_on_commit(placement.pk)
        assert not TaskRun.objects.exists()

    def test_uploads_allowed(self, on_stand: Any) -> None:
        stand.ensure_allowed("upload_check")
        stand.ensure_allowed("upload_write")

    def test_worker_skips_disabled(self, on_stand: Any, placement: Placement) -> None:
        # Пришла всё же — воркер пропускает без строки журнала.
        assert check_indexation(placement.pk) is None
        assert not TaskRun.objects.exists()

    def test_text_names_the_function(self) -> None:
        text = stand.disabled_text("collaborator_refresh")
        assert "Collaborator" in text
        assert "Эта фоновая задача" in stand.disabled_text("unknown_task")


class TestWindow:
    def test_script_gets_json(
        self, on_stand: Any, admin_client: Client, placement: Placement
    ) -> None:
        response = admin_client.post(BATCH, {"ids": [placement.pk]}, HTTP_ACCEPT="application/json")
        assert response.status_code == 200
        assert response[stand.DISABLED_HEADER] == "disabled"
        data = response.json()
        assert data["stand"] is True
        assert "Проверка индексации" in data["error"]

    def test_collaborator_says_stand_not_key(
        self,
        on_stand: Any,
        admin_client: Client,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("COLLABORATOR_API_KEY", raising=False)
        response = admin_client.post(REFRESH, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        data = response.json()
        assert data["stand"] is True
        assert collaborator_refresh.name == "collaborator_refresh"
        assert "Collaborator" in data["error"]

    def test_page_gets_message_and_back(
        self, on_stand: Any, admin_client: Client, placement: Placement
    ) -> None:
        data = {"action": "check_indexation_action", "_selected_action": [placement.pk]}
        response = admin_client.post(
            CHANGELIST, data, HTTP_REFERER=f"http://testserver{CHANGELIST}"
        )
        assert response.status_code == 302
        assert response["Location"].endswith(CHANGELIST)
        page = admin_client.get(CHANGELIST).content.decode()
        assert "seo-stand-off" in page
        assert "тестовый стенд" in page

    def test_outside_stand_nothing_changes(
        self, admin_client: Client, placement: Placement
    ) -> None:
        response = admin_client.post(BATCH, {"ids": [placement.pk]})
        assert "stand" not in response.json()


class TestAddresses:
    def test_foreign_address_aborted(self, on_stand: Any, client: Client) -> None:
        on_stand.URL_ROOT = "stend-proverki/"
        response = client.get("/admin/")
        assert response.status_code == 204
        assert response[stand.ABORT_HEADER] == "1"
        assert client.get("/healthz").status_code == 200

    def test_prod_does_not_abort(self, client: Client, settings: Any) -> None:
        settings.URL_ROOT = "tihaya-gavan/"
        assert stand.ABORT_HEADER not in client.get("/wp-admin/")


class TestHeader:
    def test_plate_and_script_on_stand(self, on_stand: Any, admin_client: Client) -> None:
        stand.write_data_mark("прод на 30.11 23:40")
        page = admin_client.get(reverse("admin:index")).content.decode()
        assert "seo-stand-plate" in page
        assert "данные: прод на 30.11 23:40" in page
        assert "seo/stand.js" in page
        assert '<meta name="seo-csrf-cookie" content="' in page

    def test_nothing_on_prod(self, admin_client: Client) -> None:
        page = admin_client.get(reverse("admin:index")).content.decode()
        assert "seo-stand-plate" not in page
        assert "seo/stand.js" not in page
        assert '<meta name="seo-csrf-cookie" content="csrftoken">' in page

    def test_no_mark(self, on_stand: Any) -> None:
        assert stand.data_text() == "данные не загружены"


def _user(username: str, password: str | None = "secret-1") -> Any:
    user = get_user_model().objects.create_user(username, password=password)
    if password is None:
        user.set_unusable_password()
        user.save()
    return user


def _run(*args: str, **options: Any) -> str:
    out = StringIO()
    call_command("stand", *args, stdout=out, **options)
    return out.getvalue()


class TestCommand:
    def test_refuses_outside_stand(self) -> None:
        with pytest.raises(CommandError, match="не тестовый стенд"):
            _run("export")

    def test_export_only_with_password(self, on_stand: Any) -> None:
        mate = _user("anna-test")
        roles.set_role(mate, roles.LINKBUILDER)
        _user("evgeniy", password=None)
        exported = json.loads(_run("export"))
        assert [item["username"] for item in exported] == ["anna-test"]
        assert exported[0]["groups"] == ["Линкбилдер"]

    def test_prepare(self, on_stand: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setenv("STAND_ADMIN_PASSWORD", "stand-pass-1")
        mate = _user("anna-test", "anna-pass-1")
        roles.set_role(mate, roles.LINKBUILDER)
        accounts = tmp_path / "accounts.json"
        accounts.write_text(_run("export"), encoding="utf-8")
        # Заливка данных прода: учётки стенда пропали, пришли люди прода.
        get_user_model().objects.all().delete()
        prod_user = _user("evgeniy", "prod-password")
        TOTPDevice.objects.create(user=prod_user, name="phone", confirmed=True)
        session = SessionStore()
        session["x"] = 1
        session.create()

        out = _run("prepare", "--source", "прод на 30.11 23:40", "--accounts", str(accounts))

        assert "stand-admin" in out
        prod_user.refresh_from_db()
        assert not prod_user.has_usable_password()
        assert not TOTPDevice.objects.exists()
        assert not Session.objects.exists()
        mate = get_user_model().objects.get(username="anna-test")
        assert mate.check_password("anna-pass-1")
        assert roles.role_of(mate) == roles.LINKBUILDER
        admin = get_user_model().objects.get(username="stand-admin")
        assert admin.check_password("stand-pass-1")
        assert admin.is_superuser and admin.is_staff
        assert stand.data_mark() is not None
        assert stand.data_text() == "данные: прод на 30.11 23:40"

    def test_admin_password(self, on_stand: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("STAND_ADMIN_PASSWORD", "first-pass")
        _run("admin")
        monkeypatch.setenv("STAND_ADMIN_PASSWORD", "second-pass")
        _run("admin")
        admin = get_user_model().objects.get(username="stand-admin")
        assert admin.check_password("second-pass")
        assert Group.objects.filter(user=admin).count() == 0


@pytest.fixture
def reload_base() -> Iterator[None]:
    yield
    importlib.reload(base)


def _load_stand(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.setenv("SITE_PATH", "stend-proverki")
    importlib.reload(base)
    importlib.reload(importlib.import_module("config.settings.prod"))
    return importlib.reload(importlib.import_module("config.settings.stand"))


@pytest.mark.usefixtures("reload_base")
class TestSettings:
    def test_own_cookies_under_own_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        settings = _load_stand(monkeypatch)
        # Cookie прода — seo_session и csrftoken на «/»: у стенда — свои и под его путём.
        assert settings.SESSION_COOKIE_NAME == "seo_stand_session"
        assert settings.CSRF_COOKIE_NAME == "seo_stand_csrftoken"
        assert settings.SESSION_COOKIE_PATH == "/stend-proverki/"
        assert settings.CSRF_COOKIE_PATH == "/stend-proverki/"
        assert settings.MESSAGE_STORAGE.endswith("SessionStorage")

    def test_https_cookies_unless_local(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("STAND_PLAIN_HTTP", raising=False)
        assert _load_stand(monkeypatch).SESSION_COOKIE_SECURE is True
        monkeypatch.setenv("STAND_PLAIN_HTTP", "true")
        local = _load_stand(monkeypatch)
        assert local.SESSION_COOKIE_SECURE is False
        assert local.CSRF_COOKIE_SECURE is False

    def test_uploads_only_and_no_code(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("LOGIN_OTP_REQUIRED", raising=False)
        settings = _load_stand(monkeypatch)
        assert settings.STAND is True
        assert settings.QUEUE_ALLOWED_TASKS == UPLOADS_ONLY
        assert settings.LOGIN_OTP_REQUIRED is False
        assert settings.DEBUG is False
