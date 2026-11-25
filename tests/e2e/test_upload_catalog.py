"""Каталог Collaborator: после «Обновить в базе» виден итог и открыт шаг «Разбор».

Кнопка отрабатывала молча: её счётчик, в отличие от «Добавить новые» и «Снять
с продажи», не обнуляется, а по полоске шагов в разбор не нажать — человек
решил, что запись не сработала (просьба 25.11.2026).
"""

import datetime as dt
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from playwright.sync_api import Page, expect
from pytest_django.live_server_helper import LiveServer

from apps.sites.models import (
    MetricSource,
    Product,
    Seller,
    Site,
    SitePrice,
    UploadKind,
    UploadStatus,
)
from apps.sites.tasks import upload_check
from apps.sites.uploads import catalog, service
from apps.sites.uploads.plan import start_of_day

from .conftest import mark, same_document

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True, serialized_rollback=True)]

PRICE_DATE = dt.date(2026, 10, 1)
HEADERS = list(catalog.REQUIRED)


@pytest.fixture(autouse=True)
def uploads_dir(settings: object, tmp_path: Path) -> None:
    settings.UPLOADS_DIR = tmp_path / "uploads"  # type: ignore[attr-defined]


def _csv(domains: list[str]) -> str:
    base = {
        "Collaborator URL": "https://collaborator.pro/x",
        "Category": "Internet",
        "Website languages": "English",
        "Website type": "Personal blog",
        "Link type article": "dofollow",
        "Advertising mark article": "No",
        "Number of links article": "1",
        "Publishing price article, EUR": "100.00",
        "DR": "40",
        "Organic traffic": "5000",
        "Keywords": "200",
    }
    lines = [";".join(f'"{header}"' for header in HEADERS)]
    for domain in domains:
        row = {**base, "Domain": f"https://www.{domain}"}
        lines.append(";".join(f'"{row.get(header, "")}"' for header in HEADERS))
    return "\n".join(lines) + "\n"


def test_update_known_shows_result_and_opens_review(
    admin_page: Page, live_server: LiveServer
) -> None:
    Product.objects.create(name="Convertio", domain="convertio.co")
    site = Site.objects.create(domain="known.com")
    price = SitePrice.objects.create(
        site=site,
        seller=Seller.collaborator(),
        placement_cents=9000,
        source=MetricSource.CSV_IMPORT,
        checked_at=start_of_day(dt.date(2026, 9, 27)),
    )
    site.price = price
    site.save(update_fields=["price"])
    content = _csv(["known.com", "fresh.com"]).encode("utf-8-sig")
    upload = service.create_upload(
        SimpleUploadedFile("collaborator.csv", content),
        kind=UploadKind.COLLABORATOR_CATALOG,
        seller=Seller.collaborator(),
        prices_date=PRICE_DATE,
    ).upload
    service.start(upload, UploadStatus.CHECKING)
    upload_check.delay(upload.pk)

    page = admin_page
    page.goto(f"{live_server.url}/admin/sites/upload/{upload.pk}/summary/")
    step = page.locator(".seo-steps li", has_text="Разбор")
    expect(page.get_by_role("button", name="Обновить в базе")).to_be_enabled()
    expect(step.locator("a")).to_have_count(0)
    expect(page.locator("[data-swap=known-done]")).to_be_hidden()

    # Запись идёт задачей очереди: страница опрашивает состояние и обновляет
    # блоки сама, без перезагрузки, — метка в окне это и проверяет.
    mark(page)
    page.get_by_role("button", name="Обновить в базе").click()
    done = page.locator("[data-swap=known-done]")
    expect(done).to_be_visible(timeout=30_000)
    expect(done).to_contain_text("Обновлено")
    expect(done).to_contain_text("площадок 1")
    expect(page.get_by_role("button", name="Обновить ещё раз")).to_be_visible()
    assert same_document(page), "экран перезагрузился целиком"

    # Шаг «Разбор» загорелся тут же, без перезагрузки, и по нему переходят.
    expect(step.locator("a")).to_have_text("4. Разбор")
    step.locator("a").click()
    expect(page.locator("h1", has_text="Разбор:")).to_be_visible()
    assert page.url.endswith(f"/upload/{upload.pk}/review/")
