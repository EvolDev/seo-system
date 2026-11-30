"""Тестовый стенд в браузере (ADR-085): полоса над шапкой и окно «здесь отключено».

На стенде кнопки, которые ставят отключённые задачи, — «Обновить из Collaborator»,
«Проверить» адрес страницы, ↻ индексации — открывают окно «Это тестовый стенд»
вместо ошибки в углу; «Понятно» его закрывает, страница не перезагружается.
"""

from typing import Any

import pytest
from playwright.sync_api import Page, expect
from pytest_django.live_server_helper import LiveServer

from apps.placements.models import Placement, PlacementStatus
from apps.sites.models import Product, Site

from .conftest import mark, same_document

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True, serialized_rollback=True)]

DIALOG = "dialog.seo-stand-dialog"


@pytest.fixture
def on_stand(settings: Any) -> None:
    settings.STAND = True
    settings.QUEUE_ALLOWED_TASKS = frozenset({"upload_check", "upload_write"})


@pytest.fixture
def placement() -> Placement:
    product, _ = Product.objects.get_or_create(
        name="Convertio", defaults={"domain": "convertio.co"}
    )
    site = Site.objects.create(domain="example.com")
    return Placement.objects.create(
        site=site,
        product=product,
        status=PlacementStatus.PLACED,
        article_url="https://example.com/post",
    )


def test_collaborator_and_url_check_open_window(
    admin_page: Page, live_server: LiveServer, on_stand: None, placement: Placement
) -> None:
    page = admin_page
    page.goto(f"{live_server.url}/admin/placements/placement/")
    expect(page.locator(".seo-stand-plate")).to_contain_text("Тестовый стенд")
    mark(page)

    page.locator("[data-collab-refresh]").click()
    dialog = page.locator(DIALOG)
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("здесь отключено: Обновление сделок из Collaborator")
    expect(page.locator(".seo-toasts .seo-toast")).to_have_count(0)
    dialog.get_by_role("button", name="Понятно").click()
    expect(dialog).to_be_hidden()

    page.locator('input[form="seo-url-check"]').fill("https://example.com/post")
    page.locator('button[form="seo-url-check"]').click()
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("Проверка адреса в индексе")
    assert same_document(page)


def test_nothing_on_prod(admin_page: Page, live_server: LiveServer) -> None:
    page = admin_page
    page.goto(f"{live_server.url}/admin/")
    expect(page.locator("#site-name")).to_be_visible()
    expect(page.locator(".seo-stand-plate")).to_have_count(0)
