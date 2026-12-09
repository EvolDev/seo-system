"""Страница «Безанкоры» (ADR-086): безанкоры продукта по языкам сайта.

Безанкор — не анкор списка страны: немецкий «hier» ведёт на convertio.co/de/ и
ставится с площадки любого региона. Поэтому страница выбирает язык, а не
регион: «Все языки» — сводка по языкам, язык — его безанкоры с долями внутри
безанкорки языка. Строка безанкора раскрывает на месте его ссылки: где
размещено и что ждёт (`anchor_views.links_view`), «← Назад» возвращает таблицу.

Размещено и ждут — по всем размещениям продукта, как в «По языкам»: язык
ссылки от региона площадки не зависит.
"""

from decimal import Decimal
from typing import Any

from django.db.models import Count, Q, Sum
from django.http import HttpRequest
from django.urls import reverse

from apps.keywords.anchor_views import dialog_context
from apps.keywords.anchors import language_stats, pct_text
from apps.keywords.models import DEFAULT_LANGUAGE, Keyword, KeywordCoverage
from apps.sites.languages import LANGUAGE_NAMES, language_name
from apps.sites.models import Product

# Параметр адреса: язык страницы; «все» — сводка по языкам.
LANG_PARAM = "lang"
ALL = "all"


def language_order(code: str) -> tuple[bool, str]:
    """Английский первым, остальные — по названию."""
    return code != DEFAULT_LANGUAGE, language_name(code)


def product_languages(product_id: int) -> list[str]:
    """Языки, на которых у продукта есть безанкоры, — для выбора на странице."""
    codes = {
        code
        for code in Keyword.objects.filter(product_id=product_id, anchor_list__isnull=True)
        .values_list("language", flat=True)
        .distinct()
        if code
    }
    return sorted(codes, key=language_order)


def language_rows(product: Product, page_url: str) -> list[dict[str, Any]]:
    """Сводка «Все языки»: безанкоров, размещено, ждут, доля языка в безанкорке."""
    anchors: dict[str, int] = {
        code: n
        for code, n in Keyword.objects.filter(
            product=product, anchor_list__isnull=True, is_active=True
        )
        .values("language")
        .annotate(n=Count("pk"))
        .values_list("language", "n")
        if code
    }
    stats = {item.language: item for item in language_stats(product.pk)}
    total = sum(item.links for item in stats.values())
    rows: list[dict[str, Any]] = []
    for code in set(anchors) | set(stats):
        stat = stats.get(code)
        links = stat.links if stat is not None else 0
        rows.append(
            {
                "code": code,
                "name": language_name(code),
                "url": f"{page_url}&{LANG_PARAM}={code}",
                "anchors": anchors.get(code, 0),
                "placed": stat.placed if stat is not None else 0,
                "waiting": stat.waiting if stat is not None else 0,
                "fact": pct_text(_percent(links, total)),
                "links": links,
            }
        )
    rows.sort(key=lambda row: (-row["links"], *language_order(row["code"])))
    return rows


def page_context(
    request: HttpRequest, product_id: int | None, language: str, languages: list[str]
) -> dict[str, Any]:
    """Шапка страницы: выбор языка, кнопки, сводка «Все языки» или итоги языка."""
    product = Product.objects.filter(pk=product_id).first() if product_id else None
    if product is None:
        return {"naked_page": None}
    page_url = request.path + f"?product={product.pk}"
    choices = [
        {"code": ALL, "name": "Все языки", "url": f"{page_url}&{LANG_PARAM}={ALL}"},
        *(
            {"code": code, "name": language_name(code), "url": f"{page_url}&{LANG_PARAM}={code}"}
            for code in languages
        ),
    ]
    inactive_query = request.GET.copy()
    inactive_query["activity"] = "inactive"
    inactive_query.pop("p", None)
    rows = Keyword.objects.filter(product=product, anchor_list__isnull=True)
    if language != ALL:
        rows = rows.filter(language=language)
    totals = KeywordCoverage.objects.filter(pk__in=rows.filter(is_active=True).values("pk"))
    sums = totals.aggregate(
        placed=Sum("links_placed"), waiting=Sum("links_waiting"), share=Sum("share")
    )
    upload_url = (
        reverse("admin:sites_upload_add")
        + f"?kind=anchors&product={product.pk}&anchor_mode=naked"
        + (f"&anchor_language={language}" if language != ALL else "")
    )
    dialog = dialog_context(product)
    return {
        "naked_page": {
            "product": product,
            "language": language,
            "language_name": language_name(language) if language != ALL else "",
            "choices": choices,
            "all": language == ALL,
            "rows": language_rows(product, page_url) if language == ALL else [],
            "anchors": rows.filter(is_active=True).count(),
            "placed": sums["placed"] or 0,
            "waiting": sums["waiting"] or 0,
            "share_sum": pct_text(sums["share"]) if sums["share"] is not None else "",
            "share_sum_ok": sums["share"] is None or sums["share"] == Decimal(100),
            "inactive_count": rows.filter(is_active=False).count(),
            "inactive_url": request.path + "?" + inactive_query.urlencode(),
            "upload_url": upload_url,
            "anchors_url": reverse("admin:keywords_keywordcoverage_changelist")
            + f"?product={product.pk}",
            "can_edit": request.user.has_perm("keywords.change_keyword"),
            "can_add": request.user.has_perm("keywords.add_keyword"),
            "share_url": reverse("admin:keywords_anchor_share"),
            # Окно «Новый безанкор»: язык — открытый на странице, иначе английский.
            "dialog": {
                **dialog,
                "naked": True,
                "languages": [(code, LANGUAGE_NAMES[code]) for code in _dialog_languages()],
                "current_language": language if language != ALL else DEFAULT_LANGUAGE,
            },
        }
    }


def _dialog_languages() -> list[str]:
    return sorted(LANGUAGE_NAMES, key=language_order)


def chosen_language(request: HttpRequest, remembered: str | None, languages: list[str]) -> str:
    """Язык страницы: из адреса, иначе выбранный тут в прошлый раз, иначе «Все языки»."""
    for value in (request.GET.get(LANG_PARAM), remembered):
        if value == ALL or (value and value in languages):
            return value
    return ALL


def language_filter(language: str) -> Q:
    return Q() if language == ALL else Q(language=language)


def _percent(part: int, whole: int) -> Decimal | None:
    if whole == 0:
        return None
    return (Decimal(part) * 100 / Decimal(whole)).quantize(Decimal("0.1"))
