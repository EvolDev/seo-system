"""«Безанкоры» (ADR-086): страница безанкоров продукта по языкам сайта.

Строки — `v_keyword_coverage` без списка (прокси `NakedCoverage`). Над списком —
выбор языка, кнопки и сводка (admin/keywords/naked_head.html); безанкор правится
панелью справа, доля — прямо в таблице, щелчок по строке раскрывает его ссылки
на месте (seo/anchors.js). Выбор языка запоминается, как регион в «Анкорах».
"""

from collections.abc import Iterator, Set
from decimal import Decimal
from typing import Any, ClassVar

from django.contrib import admin
from django.contrib.admin.views.main import ChangeList
from django.db.models import QuerySet, Sum
from django.http import HttpRequest, HttpResponse
from django.template.loader import render_to_string
from django.urls import URLPattern, path
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django.views.decorators.http import require_http_methods

from apps.keywords import coverage_export, naked_views
from apps.keywords.admin import (
    PLACED,
    WAITING,
    ActivityFilter,
    CoverageFilter,
    KeywordCoverageAdmin,
    _activity_column,
    anchors_product,
    links_count_html,
)
from apps.keywords.anchors import pct_text
from apps.keywords.models import AnchorType, KeywordCoverage, NakedCoverage
from apps.sites.admin import ProductFilter
from apps.sites.languages import language_name
from apps.sites.models import Product
from apps.workspace.filters import remember, remembered
from apps.workspace.saved_filters import screen_of
from config import export
from config.admin import RecordAdmin
from config.assets import Css, Js

SCREEN = screen_of("keywords", "nakedcoverage")
_LANGUAGE = "_seo_naked_language"
_TOTALS = "_seo_naked_totals"


def naked_language(request: HttpRequest) -> tuple[str, list[str]]:
    """Язык страницы и все языки безанкоров продукта (`naked_views.chosen_language`)."""
    if not hasattr(request, _LANGUAGE):
        product = anchors_product(request)
        languages = naked_views.product_languages(product) if product is not None else []
        chosen = naked_views.chosen_language(
            request, remembered(request, SCREEN, naked_views.LANG_PARAM), languages
        )
        if request.GET.get(naked_views.LANG_PARAM) == chosen:
            remember(request, SCREEN, naked_views.LANG_PARAM, chosen)
        setattr(request, _LANGUAGE, (chosen, languages))
    found: tuple[str, list[str]] = getattr(request, _LANGUAGE)
    return found


class LanguageFilter(admin.SimpleListFilter):
    """Язык безанкоров; «Все языки» — сводка по языкам над списком."""

    title = "язык"
    parameter_name = naked_views.LANG_PARAM

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        _, languages = naked_language(request)
        return [(naked_views.ALL, "Все языки"), *((c, language_name(c)) for c in languages)]

    def value(self) -> str | None:
        chosen, _ = naked_language(self.request)
        return chosen

    def __init__(
        self, request: HttpRequest, params: dict[str, Any], model: Any, model_admin: Any
    ) -> None:
        self.request = request
        super().__init__(request, params, model, model_admin)

    def queryset(self, request: HttpRequest, queryset: QuerySet[Any]) -> QuerySet[Any]:
        chosen, _ = naked_language(request)
        return queryset.filter(naked_views.language_filter(chosen))

    def choices(self, changelist: Any) -> Iterator[Any]:
        chosen = self.value()
        for value, label in self.lookup_choices:
            yield {
                "selected": value == chosen,
                "query_string": changelist.get_query_string({self.parameter_name: value}),
                "display": label,
            }


@admin.register(NakedCoverage)
class NakedCoverageAdmin(RecordAdmin):
    """Безанкоры продукта по языкам (ADR-086)."""

    list_display_links = None
    list_filter = (ProductFilter, LanguageFilter, ActivityFilter, CoverageFilter)
    actions = ("deactivate_selected", "activate_selected")
    search_fields = ("keyword", "target_url")
    ordering = ("language", "-share", "keyword")
    list_per_page = 200
    change_list_template = "admin/keywords/nakedcoverage/change_list.html"

    class Media:
        css: ClassVar[dict[str, tuple[Css, ...]]] = {
            "all": (Css("seo/offers.css"), Css("flags/sprite-hq.css"), Css("seo/anchors.css"))
        }
        js = (Js("seo/country-picker.js"), Js("seo/anchors.js"))

    # Права и массовые действия — как у «Анкоров»: правится сам безанкор.
    has_add_permission = KeywordCoverageAdmin.has_add_permission
    has_change_permission = KeywordCoverageAdmin.has_change_permission
    has_delete_permission = KeywordCoverageAdmin.has_delete_permission
    has_activate_permission = KeywordCoverageAdmin.has_activate_permission
    delete_roots = KeywordCoverageAdmin.delete_roots
    deactivate_selected = KeywordCoverageAdmin.deactivate_selected
    activate_selected = KeywordCoverageAdmin.activate_selected
    url_cell = KeywordCoverageAdmin.url_cell
    anchor_cell = KeywordCoverageAdmin.anchor_cell

    def get_queryset(self, request: HttpRequest) -> QuerySet[KeywordCoverage]:
        return super().get_queryset(request).filter(anchor_list__isnull=True)

    def get_list_display(self, request: HttpRequest) -> list[Any]:
        chosen, _ = naked_language(request)
        columns: list[Any] = ["anchor_cell", _activity_column(request)]
        if chosen == naked_views.ALL:
            columns.append("language_cell")
        columns += [
            "kind_cell",
            "url_cell",
            _share_column(request),
            "placed_cell",
            "waiting_cell",
            _fact_column(request),
        ]
        return columns

    @admin.display(description="язык", ordering="language")
    def language_cell(self, obj: KeywordCoverage) -> str:
        return language_name(obj.language or "")

    @admin.display(description="вид", ordering="anchor_type")
    def kind_cell(self, obj: KeywordCoverage) -> SafeString | str:
        if not obj.anchor_type:
            return ""
        return format_html('<span class="seo-chip">{}</span>', AnchorType(obj.anchor_type).label)

    @admin.display(description="Placed", ordering="-links_placed")
    def placed_cell(self, obj: KeywordCoverage) -> SafeString:
        return links_count_html(obj.pk, obj.links_placed, PLACED)

    @admin.display(description="Waiting", ordering="-links_waiting")
    def waiting_cell(self, obj: KeywordCoverage) -> SafeString:
        return links_count_html(obj.pk, obj.links_waiting, WAITING)

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        chosen, languages = naked_language(request)
        page = naked_views.page_context(request, anchors_product(request), chosen, languages)
        context = {**(extra_context or {}), **page}
        if page["naked_page"] is not None:
            name = page["naked_page"]["language_name"] or "все языки"
            context["title"] = f"Безанкоры {page['naked_page']['product'].name} · {name}"
        return super().changelist_view(request, context)

    def get_changelist(self, request: HttpRequest, **kwargs: Any) -> type[ChangeList]:
        if export.is_export(request):
            return export.ExportChangeList
        return super().get_changelist(request, **kwargs)

    def get_urls(self) -> list[URLPattern]:
        view = self.admin_site.admin_view
        own = [
            path(
                "export/<str:fmt>/",
                view(require_http_methods(["GET", "POST"])(self.export_view)),
                name=export.url_name(self),
            ),
        ]
        return own + super().get_urls()

    def _export_layout(self, request: HttpRequest) -> list[Any]:
        chosen, _ = naked_language(request)
        return coverage_export.naked_layout(
            with_language=chosen == naked_views.ALL, fact=lambda row: fact_value(request, row)
        )

    def export_choices(self, request: HttpRequest) -> list[export.Choice]:
        """Галочки окна «Выгрузить ▾» (тег `export_tools`) — колонки таблицы."""
        return coverage_export.choices(coverage_export.keys_of(self._export_layout(request)))

    def export_view(self, request: HttpRequest, fmt: str) -> HttpResponse:
        """Таблица «Безанкоров» в Excel или CSV: тот же отбор, все страницы."""
        layout = self._export_layout(request)
        chosen, _ = naked_language(request)

        def build(
            changelist: ChangeList, queryset: QuerySet[Any], wanted: Set[str]
        ) -> tuple[list[export.Sheet], str]:
            product = Product.objects.filter(pk=anchors_product(request) or 0).first()
            language = "все языки" if chosen == naked_views.ALL else language_name(chosen)
            name = (
                f"Безанкоры {product.name if product else ''} {language}"
                f" {timezone.localdate():%d.%m.%Y}"
            )
            sheet = coverage_export.sheet("Безанкоры", layout, queryset, wanted)
            return [sheet], " ".join(name.split())

        return export.export_view(self, request, fmt, self.export_choices(request), build)


def _language_totals(request: HttpRequest) -> dict[str, int]:
    """Ссылок на активные безанкоры по языкам — знаменатель «факта» строки."""
    if not hasattr(request, _TOTALS):
        product = anchors_product(request) or 0
        rows = (
            KeywordCoverage.objects.filter(
                product_id=product, anchor_list__isnull=True, is_active=True
            )
            .values("language")
            .annotate(placed=Sum("links_placed"), waiting=Sum("links_waiting"))
        )
        totals = {
            row["language"]: (row["placed"] or 0) + (row["waiting"] or 0)
            for row in rows
            if row["language"]
        }
        setattr(request, _TOTALS, totals)
    found: dict[str, int] = getattr(request, _TOTALS)
    return found


def _share_column(request: HttpRequest) -> Any:
    editable = request.user.has_perm("keywords.change_keyword")

    def cell(obj: KeywordCoverage) -> SafeString:
        value = f"{obj.share.normalize():f}" if obj.share is not None else ""
        return SafeString(
            render_to_string(
                "admin/keywords/_share_input.html",
                {
                    "page": {"can_edit": editable},
                    "kind": "naked",
                    "id": obj.pk,
                    "field": "share",
                    "value": value,
                    "label": obj.keyword,
                },
            )
        )

    cell.short_description = "Цель"  # type: ignore[attr-defined]
    cell.admin_order_field = "share"  # type: ignore[attr-defined]
    cell.__name__ = "share_cell"
    return cell


def fact_value(request: HttpRequest, obj: KeywordCoverage) -> Decimal | None:
    """«Факт» строки: доля её ссылок среди ссылок на активные безанкоры языка, %."""
    total = _language_totals(request).get(obj.language or "", 0)
    if total == 0 or not obj.is_active:
        return None
    links = obj.links_placed + obj.links_waiting
    return (Decimal(links) * 100 / Decimal(total)).quantize(Decimal("0.1"))


def _fact_column(request: HttpRequest) -> Any:
    def cell(obj: KeywordCoverage) -> str:
        value = fact_value(request, obj)
        return "—" if value is None else pct_text(value)

    cell.short_description = "Факт"  # type: ignore[attr-defined]
    cell.__name__ = "fact_cell"
    return cell
