"""Экран «Загрузки»: файл → колонки → сводка до записи → разбор (E1-08, ADR-044).

Как выглядит — прототип `docs/prototypes/price-review.html`. Проверка и
запись идут задачами очереди: страница сводки опрашивает состояние
загрузки и показывает итог, когда задача закончила. Решения в разборе —
без перезагрузки страницы: JSON-запросы из `seo/upload-review.js`, тем же
приёмом, что кнопки индексации (ADR-042).
"""

import datetime as dt
import json
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, ClassVar
from urllib.parse import urlencode

from django import forms
from django.contrib import admin, messages
from django.contrib.auth.models import User
from django.db.models import Count, Q, QuerySet
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import URLPattern, path, reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django.views.decorators.http import require_GET, require_POST

from apps.keywords.models import DEFAULT_LANGUAGE, DEFAULT_REGION, AnchorList
from apps.sites import countries
from apps.sites.display import delta_html, price_html, seller_mark, writing_html
from apps.sites.languages import LANGUAGE_NAMES
from apps.sites.models import (
    UPLOADS_FOR_PRODUCT,
    Product,
    Seller,
    SiteCountryMetric,
    Upload,
    UploadItem,
    UploadKind,
    UploadStatus,
)
from apps.sites.offers import CURRENCIES, money
from apps.sites.rates import latest_rates
from apps.sites.tasks import upload_check, upload_write
from apps.sites.uploads import anchors, filters, placements, review, service, undo
from apps.sites.uploads.apply import Part, list_name
from apps.sites.uploads.columns import Confidence
from apps.workspace.products import working_product_id
from config.admin import PER_PAGE_CHOICES, PER_PAGE_PARAM, RecordAdmin
from config.assets import Css
from config.run_id import bind_run_id, new_run_id

# Запрос со страницы без перезагрузки (seo/uploads.js) — ответ JSON.
AJAX_HEADER = "X-Seo-Ajax"
ALLOWED_SUFFIXES = (".xlsx", ".xlsm", ".csv", ".tsv", ".txt")


class UploadForm(forms.Form):
    kind = forms.ChoiceField(
        label="Что загружаем",
        # «Сверка с Collaborator» — не файл, её записывает экран сверки (E11-01).
        choices=[(k, label) for k, label in UploadKind.choices if k != UploadKind.COLLABORATOR],
        initial=UploadKind.PRICE_LIST,
        widget=forms.RadioSelect,
    )
    # У размещений и ссылающихся доменов — чьи они (E1-09).
    product = forms.ModelChoiceField(
        label="Продукт",
        queryset=Product.objects.order_by("pk"),
        required=False,
        empty_label="— выберите —",
    )
    anchor_policy = forms.ChoiceField(
        label="Обновление списка анкоров",
        choices=anchors.POLICY_CHOICES,
        initial=anchors.Policy.MERGE,
        required=False,
    )
    anchor_mode = forms.ChoiceField(
        label="Состав файла анкоров",
        choices=anchors.MODE_CHOICES,
        initial=anchors.Mode.AUTO,
        required=False,
    )
    seller = forms.ModelChoiceField(
        label="Продавец",
        queryset=Seller.objects.filter(is_collaborator=False).order_by("name"),
        required=False,
        empty_label="— выберите —",
        # Продавцов полсотни: поле с поиском вместо длинного списка (seo/picker.js).
        widget=forms.Select(attrs={"data-search": "Найти продавца…"}),
    )
    new_seller = forms.CharField(label="или новый продавец", required=False, max_length=200)
    # «От кого» у файла размещений — сотрудник: подставится в строки без своей колонки.
    employee = forms.ModelChoiceField(
        label="Сотрудник",
        queryset=User.objects.order_by("first_name", "username"),
        required=False,
        empty_label="— никто —",
        widget=forms.Select(attrs={"data-search": "Найти сотрудника…"}),
    )
    new_employee = forms.CharField(label="или новый сотрудник", required=False, max_length=150)
    new_seller_currency = forms.ChoiceField(
        label="Валюта его прайсов",
        choices=[(c, c) for c in CURRENCIES],
        initial="USD",
        required=False,
    )
    # У анкоров — регион списка (ADR-075): новая страна заведёт новый список.
    anchor_country = forms.ChoiceField(
        label="Регион списка",
        choices=lambda: [(c.code, c.label) for c in countries.all_countries()],
        initial=DEFAULT_REGION,
        required=False,
    )
    # У файла безанкорки — язык строк без колонки «Язык» (ADR-086): региона у
    # безанкоров нет.
    anchor_language = forms.ChoiceField(
        label="Язык безанкоров",
        choices=anchors.upload_language_choices,
        initial=DEFAULT_LANGUAGE,
        required=False,
    )
    # Только у выгрузки Ahrefs: в файле страны нет, её выбирают так же, как в Ahrefs (ADR-045).
    country = forms.ChoiceField(
        label="Страна выгрузки",
        choices=lambda: [
            ("", "Все страны"),
            *((c.code, c.label) for c in countries.all_countries()),
        ],
        required=False,
    )
    # Каталог и прайс (ADR-089): страны площадок файла — добавляются им и входят
    # в название рабочего списка. Скрипт угадывает их по имени файла (…_USA.csv).
    site_countries = forms.MultipleChoiceField(
        label="Страны площадок",
        choices=lambda: [(c.code, c.label) for c in countries.all_countries()],
        required=False,
    )
    prices_date = forms.DateField(
        label="Дата цен",
        initial=lambda: timezone.localdate(),
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="Цены станут снимком на эту дату. Повторная загрузка с той же датой "
        "обновит его, а не задвоит.",
    )
    file = forms.FileField(label="Файл", help_text="xlsx или csv.")

    def clean_file(self) -> Any:
        file = self.cleaned_data["file"]
        name = (file.name or "").lower()
        if not name.endswith(ALLOWED_SUFFIXES):
            raise forms.ValidationError("Нужен файл xlsx или csv.")
        return file

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        kind = data.get("kind")
        data["anchor_mode"] = (
            anchors.Mode(data.get("anchor_mode") or anchors.Mode.AUTO)
            if kind == UploadKind.ANCHORS
            else anchors.Mode.AUTO
        )
        data["anchor_policy"] = (
            anchors.Policy(data.get("anchor_policy") or anchors.Policy.MERGE)
            if kind == UploadKind.ANCHORS
            else anchors.Policy.MERGE
        )
        if kind in UPLOADS_FOR_PRODUCT and data.get("product") is None:
            raise forms.ValidationError("Выберите продукт: чьи это размещения или ссылки.")
        if kind not in UPLOADS_FOR_PRODUCT:
            data["product"] = None
        if kind != UploadKind.PLACEMENTS:
            data["employee"] = None
            data["new_employee"] = ""
        if kind == UploadKind.ANCHORS:
            # Страна загрузки анкоров — регион списка; без выбора — США, как анкоры до регионов.
            data["country"] = data.get("anchor_country") or DEFAULT_REGION
            data["anchor_language"] = (
                data.get("anchor_language") or DEFAULT_LANGUAGE
                if data["anchor_mode"] == anchors.Mode.NAKED
                else None
            )
        elif kind != UploadKind.AHREFS_BATCH:
            data["country"] = ""
        if kind not in (UploadKind.PRICE_LIST, UploadKind.COLLABORATOR_CATALOG):
            data["site_countries"] = []
        if kind in (UploadKind.AHREFS_BATCH, UploadKind.REF_DOMAINS, UploadKind.ANCHORS):
            # Замер и ссылки — наши, из Ahrefs, анкоры — наши: продавца нет.
            data["seller"] = None
            return data
        if kind == UploadKind.COLLABORATOR_CATALOG:
            data["seller"] = Seller.collaborator()
            return data
        name = " ".join((data.get("new_seller") or "").split())
        if data.get("seller") is None and not name:
            if kind == UploadKind.PLACEMENTS:
                # У размещений «от кого» необязательно: продавец может быть в строках.
                return data
            raise forms.ValidationError("Выберите продавца или впишите нового.")
        if data.get("seller") is None:
            existing = Seller.objects.filter(name__iexact=name).first()
            if existing is not None and existing.is_collaborator and kind == UploadKind.PRICE_LIST:
                raise forms.ValidationError("Collaborator загружается как «Каталог Collaborator».")
            data["seller_name"] = name
            data["seller_existing"] = existing
        return data


@admin.register(Upload)
class UploadAdmin(RecordAdmin):
    """Список загрузок и их путь. Строку не правят: открыть — значит продолжить."""

    list_display = (
        "file_cell",
        "source_cell",
        "date_cell",
        "sites_cell",
        "progress_cell",
        "status_cell",
        "list_cell",
        "created_at",
    )
    list_display_links = None
    list_filter = ("kind", "status", "seller")
    ordering = ("-created_at", "-pk")
    list_per_page = 50

    class Media:
        css: ClassVar[dict[str, tuple[Css, ...]]] = {
            "all": (Css("seo/offers.css"), Css("seo/uploads.css"))
        }

    def get_queryset(self, request: HttpRequest) -> QuerySet[Upload]:
        need = Count("items", filter=Q(items__needs_decision=True))
        pending = Count(
            "items", filter=Q(items__needs_decision=True, items__price__reviewed_at__isnull=True)
        )
        queryset: QuerySet[Upload] = super().get_queryset(request)
        return queryset.select_related("seller", "product", "employee", "site_list").annotate(
            need=need, pending=pending
        )

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        # Штатной формы правки нет: загрузку продолжают по шагам.
        return False

    # ---------- Отмена загрузки (ADR-060) ----------
    # Удалить загрузку — значит отменить её: база возвращается к состоянию до
    # неё по журналу (`uploads/undo.py`). Штатные подтверждение и «Удалить
    # выбранные» Django — с нашими словами (шаблоны `admin/sites/upload/`).

    def get_actions(self, request: HttpRequest, *args: Any, **kwargs: Any) -> dict[str, Any]:
        actions: dict[str, Any] = super().get_actions(request, *args, **kwargs)
        if "delete_selected" in actions:
            func, name, _ = actions["delete_selected"]
            actions["delete_selected"] = (func, name, "Отменить отмеченные загрузки")
        return actions

    def get_deleted_objects(
        self, objs: Any, request: HttpRequest
    ) -> tuple[list[Any], dict[str, int], set[str], list[str]]:
        uploads = sorted(objs, key=lambda upload: -upload.pk)
        chosen = {upload.pk for upload in uploads}
        names: list[Any] = []
        protected: list[str] = []
        for upload in uploads:
            later = [u for u in undo.later_uploads(upload) if u.pk not in chosen]
            if later:
                protected.append(
                    f"«{upload}»: её строки потом меняли более поздние загрузки — сначала "
                    "отмените их: " + ", ".join(f"«{u}»" for u in later)
                )
                continue
            names += [str(upload), undo.preview(upload).lines() if len(uploads) == 1 else []]
        return names, {}, set(), protected

    def delete_model(self, request: HttpRequest, obj: Upload) -> None:
        undo.undo(obj)

    def delete_queryset(self, request: HttpRequest, queryset: Iterable[Upload]) -> None:
        for upload in sorted(queryset, key=lambda u: -u.pk):
            undo.undo(upload)

    def delete_roots(self, objs: Iterable[Any]) -> dict[Any, list[int]]:
        raise NotImplementedError("загрузка не удаляется, а отменяется: uploads/undo.py")

    # ---------- Колонки списка ----------

    @admin.display(description="файл")
    def file_cell(self, obj: Upload) -> SafeString:
        return format_html(
            '<a href="{}">{}</a><div class="seo-sub">{}</div>',
            _step_url(obj),
            obj.file_name,
            obj.get_kind_display(),
        )

    @admin.display(description="чей файл")
    def source_cell(self, obj: Upload) -> SafeString:
        if obj.kind == UploadKind.PLACEMENTS:
            whose = [obj.seller.name] if obj.seller is not None else []
            if obj.employee is not None:
                whose.append(placements.employee_name(obj.employee))
            return format_html(
                'Размещения {}<div class="seo-sub">{}</div>',
                obj.product,
                ", ".join(whose) or "от кого — в строках файла",
            )
        if obj.kind == UploadKind.REF_DOMAINS:
            return format_html('Ahrefs<div class="seo-sub">ссылаются на {}</div>', obj.product)
        if obj.kind == UploadKind.COLLABORATOR:
            return format_html('Сверка с Collaborator<div class="seo-sub">{}</div>', obj.product)
        if obj.kind == UploadKind.ANCHORS:
            # Регион списка (ADR-075); загрузки до регионов — основной список, США.
            region = obj.country or DEFAULT_REGION
            return format_html(
                'Анкоры<div class="seo-sub">{} · {}{}</div>',
                obj.product,
                countries.flag_html(region),
                countries.name(region),
            )
        if obj.seller is not None:
            return format_html("{}", obj.seller.name)
        where = countries.name(obj.country) if obj.country else "все страны"
        flag = countries.flag_html(obj.country or countries.GLOBE)
        return format_html('Ahrefs<div class="seo-sub">{}{}</div>', flag, where)

    @admin.display(description="дата", ordering="prices_date")
    def date_cell(self, obj: Upload) -> SafeString:
        # У прайса и каталога — дата цен, у Ahrefs — замера и выгрузки, у размещений — файла.
        what = {
            UploadKind.AHREFS_BATCH: "замер",
            UploadKind.REF_DOMAINS: "выгрузка",
            UploadKind.PLACEMENTS: "файл",
            UploadKind.ANCHORS: "файл",
            UploadKind.COLLABORATOR: "сверка",
        }.get(UploadKind(obj.kind), "цены")
        return format_html('{}<div class="seo-sub">{}</div>', f"{obj.prices_date:%d.%m.%Y}", what)

    @admin.display(description="площадок")
    def sites_cell(self, obj: Upload) -> str:
        data = obj.result or obj.summary or {}
        sites = data.get("sites")
        return f"{sites:,}".replace(",", " ") if isinstance(sites, int) else "—"

    @admin.display(description="разобрано")
    def progress_cell(self, obj: Upload) -> SafeString:
        need = getattr(obj, "need", 0)
        # Разбор — у прайса, каталога и цен из файла размещений (ADR-060).
        reviewed = obj.kind in (
            UploadKind.PRICE_LIST,
            UploadKind.COLLABORATOR_CATALOG,
            UploadKind.PLACEMENTS,
        )
        if obj.status != UploadStatus.DONE or not reviewed:
            return format_html('<span class="seo-flat">{}</span>', "—")
        if not need:
            return format_html('<span class="seo-chip seo-down">{}</span>', "решать нечего")
        done = need - getattr(obj, "pending", 0)
        chip = (
            '<span class="seo-chip seo-down">разобрано</span>'
            if done == need
            else '<span class="seo-chip seo-up">ждёт разбора</span>'
        )
        return format_html("{} из {} {}", done, need, SafeString(chip))

    @admin.display(description="состояние")
    def status_cell(self, obj: Upload) -> SafeString:
        if obj.status == UploadStatus.FAILED:
            return format_html(
                '<span class="seo-chip seo-up" title="{}">{}</span>',
                obj.error or "",
                obj.get_status_display(),
            )
        return format_html("{}", obj.get_status_display())

    @admin.display(description="рабочий список")
    def list_cell(self, obj: Upload) -> SafeString:
        if obj.site_list is None:
            return format_html("{}", "—")
        return format_html('<a href="{}">{}</a>', _sites_url(obj), obj.site_list.name)

    # ---------- Шаги ----------

    def get_urls(self) -> list[URLPattern]:
        view = self.admin_site.admin_view
        own = [
            path("<int:upload_id>/columns/", view(self.columns_view), name="sites_upload_columns"),
            path(
                "<int:upload_id>/summary/",
                view(require_GET(self.summary_view)),
                name="sites_upload_summary",
            ),
            path(
                "<int:upload_id>/write/",
                view(require_POST(self.write_view)),
                name="sites_upload_write",
            ),
            path(
                "<int:upload_id>/recheck/",
                view(require_POST(self.recheck_view)),
                name="sites_upload_recheck",
            ),
            path(
                "<int:upload_id>/count/",
                view(require_POST(self.count_view)),
                name="sites_upload_count",
            ),
            path(
                "<int:upload_id>/state/",
                view(require_GET(self.state_view)),
                name="sites_upload_state",
            ),
            path(
                "<int:upload_id>/review/",
                view(require_GET(self.review_view)),
                name="sites_upload_review",
            ),
            path(
                "<int:upload_id>/review/decide/",
                view(require_POST(self.decide_view)),
                name="sites_upload_decide",
            ),
            path(
                "<int:upload_id>/review/undo/",
                view(require_POST(self.undo_view)),
                name="sites_upload_undo",
            ),
        ]
        return own + super().get_urls()

    def change_view(
        self,
        request: HttpRequest,
        object_id: str,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        if not str(object_id).isdigit():
            raise Http404("Нет такой загрузки")
        upload = get_object_or_404(Upload, pk=object_id)
        return HttpResponseRedirect(_step_url(upload))

    def add_view(
        self, request: HttpRequest, form_url: str = "", extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        if not self.has_add_permission(request):
            return HttpResponse(status=403)
        form = UploadForm(
            request.POST or None, request.FILES or None, initial=_last_choice(request)
        )
        if request.method == "POST" and form.is_valid():
            data = form.cleaned_data
            kind = UploadKind(data["kind"])
            seller = data["seller"] or data.get("seller_existing")
            if seller is None and data.get("seller_name"):
                seller = Seller.objects.create(
                    name=data["seller_name"], currency=data.get("new_seller_currency") or "USD"
                )
            employee = data.get("employee")
            new_employee = " ".join((data.get("new_employee") or "").split())
            if employee is None and new_employee:
                employee = placements.find_employee(new_employee) or placements.create_employee(
                    new_employee
                )
            created = service.create_upload(
                data["file"],
                kind=kind,
                seller=seller,
                prices_date=data["prices_date"],
                country=data.get("country") or None,
                site_countries=data.get("site_countries") or None,
                product=data.get("product"),
                employee=employee,
                anchor_mode=data["anchor_mode"],
                anchor_policy=data["anchor_policy"],
                anchor_language=data.get("anchor_language"),
                author=request.user,
            )
            upload = created.upload
            if created.duplicate:
                opened = "разбор" if kind == UploadKind.PRICE_LIST else "итог"
                messages.info(
                    request, f"Этот файл с этой датой уже загружен — открыт его {opened}."
                )
                return HttpResponseRedirect(_step_url(upload))
            if upload.status == UploadStatus.NEW and not service.needs_questions(upload):
                # Каталог и знакомый прайс — без вопросов, сразу проверка.
                _start_check(upload)
            return HttpResponseRedirect(_step_url(upload))
        used = set(SiteCountryMetric.objects.values_list("country", flat=True).distinct())
        # Регионы, у которых уже есть списки анкоров, — первыми (ADR-075).
        lists = {item.country: item for item in AnchorList.objects.select_related("product")}
        context = {
            **self._context(request, "Новая загрузка", step=1),
            "form": form,
            "chosen_country": str(form["country"].value() or ""),
            "site_countries": [str(code) for code in form["site_countries"].value() or ()],
            # Страны, под которые уже грузили выгрузки, — первыми: чаще всего нужны они.
            "used_countries": [c for c in countries.all_countries() if c.code in used],
            "countries": countries.all_countries(),
            "globe": countries.GLOBE,
            "anchor_country": str(form["anchor_country"].value() or DEFAULT_REGION),
            "list_countries": [c for c in countries.all_countries() if c.code in lists],
        }
        return TemplateResponse(request, "admin/sites/upload/new.html", context)

    def columns_view(self, request: HttpRequest, upload_id: int) -> HttpResponse:
        upload = get_object_or_404(
            Upload.objects.select_related("seller", "product", "employee"), pk=upload_id
        )
        if not self.has_add_permission(request):
            return HttpResponse(status=403)
        if not service.has_columns_step(upload) or upload.status not in (
            UploadStatus.NEW,
            UploadStatus.CHECKED,
            UploadStatus.FAILED,
        ):
            return HttpResponseRedirect(_step_url(upload))
        errors: list[str] = []
        if request.method == "POST":
            header_row = _int(request.POST.get("header_row"))
            if header_row and header_row != upload.header_row:
                service.prepare(upload, header_row=header_row)
                messages.info(
                    request, f"Заголовки взяты из строки {header_row} — проверьте колонки."
                )
                return HttpResponseRedirect(_url("columns", upload))
            mapping = {
                str(column["key"]): _chosen_field(request, str(column["key"]))
                for column in upload.columns or []
            }
            if upload.kind == UploadKind.ANCHORS:
                mapping[anchors.MODE_KEY] = (
                    request.POST.get("anchor_mode") or anchors.mode(upload.mapping).value
                )
                mapping[anchors.POLICY_KEY] = (
                    request.POST.get("anchor_policy") or anchors.policy(upload.mapping).value
                )
            errors = service.confirm_mapping(
                upload, mapping, request.POST.get("currency") or upload.currency or "EUR"
            )
            if not errors:
                _start_check(upload)
                return HttpResponseRedirect(_url("summary", upload))
        columns = upload.columns or []
        if errors:
            # Ошибка разметки не должна стирать выбор человека: показываем то,
            # что он отправил, а не прошлые догадки (просьба 06.10.2026).
            columns = [
                column | {"field": mapping.get(str(column["key"]), column.get("field"))}
                for column in columns
            ]
        context = {
            **self._context(request, "Колонки файла", step=2, upload=upload),
            "errors": errors,
            "asked": [c for c in columns if c.get("ask")],
            "known": [c for c in columns if not c.get("ask") and c.get("filled")],
            "empty": [c for c in columns if not c.get("filled")],
            "fields": service.field_choices(upload),
            "placements_kind": upload.kind == UploadKind.PLACEMENTS,
            "anchors_kind": upload.kind == UploadKind.ANCHORS,
            "anchor_policies": anchors.POLICY_CHOICES,
            "anchor_policy": request.POST.get("anchor_policy")
            or anchors.policy(upload.mapping).value
            if upload.kind == UploadKind.ANCHORS
            else anchors.Policy.MERGE.value,
            "anchor_modes": anchors.MODE_CHOICES,
            "anchor_mode": request.POST.get("anchor_mode") or anchors.mode(upload.mapping).value
            if upload.kind == UploadKind.ANCHORS
            else anchors.Mode.AUTO.value,
            "confidence": {c.value: _confidence_class(c) for c in Confidence},
            "currencies": sorted({*CURRENCIES, upload.currency or "EUR"}),
            # Откуда система взяла валюту: «валюта продавца по умолчанию» значит,
            # что знака валюты в файле нет и её стоит проверить глазами (E1-24).
            "currency_hint": service.currency_hint(upload),
            "rates": latest_rates(),
        }
        return TemplateResponse(request, "admin/sites/upload/columns.html", context)

    def summary_view(self, request: HttpRequest, upload_id: int) -> HttpResponse:
        upload = get_object_or_404(
            Upload.objects.select_related("seller", "product", "employee", "site_list"),
            pk=upload_id,
        )
        catalog_kind = upload.kind == UploadKind.COLLABORATOR_CATALOG
        if upload.kind == UploadKind.AHREFS_BATCH:
            return self._ahrefs_summary(request, upload)
        if upload.kind == UploadKind.PLACEMENTS:
            return self._placements_summary(request, upload)
        if upload.kind == UploadKind.REF_DOMAINS:
            return self._refdomains_summary(request, upload)
        if upload.kind == UploadKind.ANCHORS:
            return self._anchors_summary(request, upload)
        if upload.status == UploadStatus.DONE and not catalog_kind:
            return HttpResponseRedirect(_url("review", upload))
        if upload.status == UploadStatus.NEW:
            return HttpResponseRedirect(_step_url(upload))
        busy = upload.status in (UploadStatus.CHECKING, UploadStatus.WRITING)
        context = {
            **self._context(request, "Сводка до записи", step=3, upload=upload),
            "summary": upload.summary or {},
            "issues": service.issues(upload),
            "busy": busy,
            "list_name": list_name(upload.source_name, upload.prices_date, upload.site_countries),
            "writing_amount": _amount(upload.writing_cents),
            "announce_amount": _amount(upload.announce_cents),
        }
        if catalog_kind and not busy and upload.status != UploadStatus.FAILED:
            context.update(_catalog_context(upload))
            context["title"] = "Каталог Collaborator: что записать"
            return TemplateResponse(request, "admin/sites/upload/catalog.html", context)
        return TemplateResponse(request, "admin/sites/upload/summary.html", context)

    def _ahrefs_summary(self, request: HttpRequest, upload: Upload) -> HttpResponse:
        """Выгрузка Ahrefs: сводка до записи, а после — итог. Разбора нет: решать нечего."""
        if upload.status == UploadStatus.NEW:
            # Проверка не запустилась (сбой при отправке) — запускаем сейчас.
            _start_check(upload)
        done = upload.status == UploadStatus.DONE
        country = countries.get(upload.country)
        regions = reverse("admin:sites_productsitelatest_changelist")
        context = {
            **self._context(
                request,
                "Записано" if done else "Сводка до записи",
                step=3 if done else 2,
                upload=upload,
            ),
            "steps": ["Файл", "Сводка до записи", "Записано"],
            "summary": upload.summary or {},
            "result": upload.result or {},
            "busy": upload.status in (UploadStatus.CHECKING, UploadStatus.WRITING),
            "done": done,
            "country": country,
            "country_flag": countries.flag_html(country.code) if country else "",
            "sites_url": f"{regions}?region={country.code}" if country else regions,
        }
        return TemplateResponse(request, "admin/sites/upload/ahrefs.html", context)

    def _refdomains_summary(self, request: HttpRequest, upload: Upload) -> HttpResponse:
        """Ссылающиеся домены Ahrefs: сводка до записи и итог. Разбора нет (ADR-051)."""
        if upload.status == UploadStatus.NEW:
            # Проверка не запустилась (сбой при отправке) — запускаем сейчас.
            _start_check(upload)
        done = upload.status == UploadStatus.DONE
        sites = reverse("admin:sites_productsitelatest_changelist")
        refs = reverse("admin:sites_productrefdomain_changelist")
        context = {
            **self._context(
                request,
                "Записано" if done else "Сводка до записи",
                step=3 if done else 2,
                upload=upload,
            ),
            "steps": ["Файл", "Сводка до записи", "Записано"],
            "summary": upload.summary or {},
            "result": upload.result or {},
            "counts": (upload.result or {}).get("counts") or {},
            "busy": upload.status in (UploadStatus.CHECKING, UploadStatus.WRITING),
            "done": done,
            # Продукт списка задаёт шапка (ADR-063), в адрес его не кладём.
            "linking_url": f"{sites}?list=all&refs=only",
            "lost_url": f"{sites}?list=all&refs=lost",
            "list_url": f"{refs}?product__id__exact={upload.product_id}",
        }
        return TemplateResponse(request, "admin/sites/upload/refdomains.html", context)

    def _anchors_summary(self, request: HttpRequest, upload: Upload) -> HttpResponse:
        """Файл анкоров (E3-05): сводка «что сведётся с базой» до записи и итог после."""
        if upload.status == UploadStatus.NEW:
            return HttpResponseRedirect(_step_url(upload))
        done = upload.status == UploadStatus.DONE
        result = upload.result or {}
        context = {
            **self._context(
                request,
                "Записано" if done else "Сводка до записи",
                step=4 if done else 3,
                upload=upload,
            ),
            "steps": ["Файл", "Колонки", "Сводка до записи", "Записано"],
            "summary": upload.summary or {},
            "anchor_sync": anchors.policy(upload.mapping) == anchors.Policy.SYNC,
            # Регион списка (ADR-075): у загрузок до регионов страны нет — основной, США.
            "region_flag": countries.flag_html(upload.country or DEFAULT_REGION),
            "counts": result.get("counts") or {},
            "busy": upload.status in (UploadStatus.CHECKING, UploadStatus.WRITING),
            "done": done,
            "anchors_url": reverse("admin:keywords_keywordcoverage_changelist")
            + f"?product={upload.product_id}"
            + _list_param(upload),
        }
        return TemplateResponse(request, "admin/sites/upload/anchors.html", context)

    def _placements_summary(self, request: HttpRequest, upload: Upload) -> HttpResponse:
        """Файл размещений: сводка до записи, а после — итог и разбор цен (ADR-051, ADR-060)."""
        if upload.status == UploadStatus.NEW:
            return HttpResponseRedirect(_step_url(upload))
        done = upload.status == UploadStatus.DONE
        summary = upload.summary or {}
        result = upload.result or {}
        context = {
            **self._context(
                request,
                "Записано" if done else "Сводка до записи",
                step=4 if done else 3,
                upload=upload,
            ),
            "steps": ["Файл", "Колонки", "Сводка до записи", "Записано"],
            "summary": summary,
            "result": result,
            "counts": result.get("counts") or {},
            "busy": upload.status in (UploadStatus.CHECKING, UploadStatus.WRITING),
            "done": done,
            "list_name": placements.list_name(upload.get_product(), upload.prices_date),
            "sites_url": _sites_url(upload) if upload.site_list_id else None,
            "placements_url": reverse("admin:placements_placement_changelist"),
        }
        if done:
            # Цены продавцов из файла — в разбор, как у прайса (ADR-060).
            reviewed, need = review.progress(upload)
            context["review_items"] = UploadItem.objects.filter(upload=upload).exists()
            context["review_need"] = need
            context["review_pending"] = need - reviewed
        return TemplateResponse(request, "admin/sites/upload/placements.html", context)

    def write_view(self, request: HttpRequest, upload_id: int) -> HttpResponse:
        """Запуск записи. Из страницы — JSON (без перезагрузки), без скрипта — переход."""
        upload = get_object_or_404(Upload, pk=upload_id)
        if not self.has_add_permission(request):
            return _answer(request, upload, error="Нет прав на загрузку.", status=403)
        action = request.POST.get("action") or service.Action.ALL
        catalog_kind = upload.kind == UploadKind.COLLABORATOR_CATALOG
        allowed = (
            (UploadStatus.CHECKED, UploadStatus.DONE) if catalog_kind else (UploadStatus.CHECKED,)
        )
        if action not in service.Action.__members__.values() or upload.status not in allowed:
            return _answer(request, upload, error="Сейчас запустить нельзя — обновите страницу.")
        if catalog_kind and action == service.Action.ALL:
            # У каталога — только кнопки «Обновить в базе» и «Добавить новые».
            return _answer(
                request, upload, error="Выберите «Обновить в базе» или «Добавить новые»."
            )
        if action == service.Action.REPLACE and upload.kind != UploadKind.PLACEMENTS:
            return _answer(request, upload, error="Сейчас запустить нельзя — обновите страницу.")
        if action == service.Action.WITHDRAW:
            if not catalog_kind:
                return _answer(
                    request, upload, error="Сейчас запустить нельзя — обновите страницу."
                )
            # Выгрузку с фильтром от полного каталога не отличить: снимаем, только
            # если человек подтвердил, что файл — вся база Collaborator (ADR-068).
            if request.POST.get("full") != "1":
                return _answer(
                    request,
                    upload,
                    error="Отметьте, что файл — полный каталог Collaborator, без фильтров.",
                )
            if ((upload.summary or {}).get("absent") or {}).get("looks_partial"):
                return _answer(
                    request,
                    upload,
                    error="Снимется больше площадок, чем есть в файле — похоже на выгрузку "
                    "с фильтром. С такого файла снимать с продажи нельзя.",
                )
        parts = [p for p in request.POST.getlist("parts") if p in Part.__members__.values()]
        if not catalog_kind:
            parts = [p.value for p in Part]
        if action == service.Action.KNOWN and not parts:
            return _answer(
                request, upload, error="Отметьте, что обновить: цены, метрики или описание."
            )
        try:
            spec = filters.parse_spec(json.loads(request.POST.get("filters") or "{}"))
        except ValueError:
            spec = {}
        if upload.kind == UploadKind.PRICE_LIST:
            # Написание и анонс для площадок без своей цены в файле (ADR-071).
            extra: dict[str, int | None] = {}
            for name, label in (("writing", "написания"), ("announce", "анонса")):
                raw = (request.POST.get(name) or "").strip()
                cents = _cents(raw)
                if raw and cents is None:
                    return _answer(
                        request, upload, error=f"Цена {label} — число, например 30 или 0."
                    )
                extra[f"{name}_cents"] = cents
            for field, value in extra.items():
                setattr(upload, field, value)
            upload.save(update_fields=list(extra))
        service.start(upload, UploadStatus.WRITING)
        with bind_run_id(upload.run_id or new_run_id()):
            upload_write.delay(upload.pk, action, parts, spec)
        return _answer(request, upload)

    def recheck_view(self, request: HttpRequest, upload_id: int) -> HttpResponse:
        """«Пересчитать сводку»: база могла измениться с проверки — посчитать заново."""
        upload = get_object_or_404(Upload, pk=upload_id)
        if not self.has_add_permission(request):
            return HttpResponse(status=403)
        if upload.status in (UploadStatus.CHECKED, UploadStatus.DONE):
            _start_check(upload)
        return _answer(request, upload)

    def count_view(self, request: HttpRequest, upload_id: int) -> JsonResponse:
        """Живой счётчик «будет добавлено» для фильтров каталога."""
        upload = get_object_or_404(Upload, pk=upload_id)
        try:
            spec = filters.parse_spec(json.loads(request.body).get("filters"))
        except (ValueError, AttributeError):
            return JsonResponse({"error": "Неверный запрос."}, status=400)
        count = filters.count_new(upload, spec)
        return JsonResponse(
            {"passed": count.passed, "total": count.total, "text": filters.describe(spec)}
        )

    def state_view(self, request: HttpRequest, upload_id: int) -> JsonResponse:
        upload = get_object_or_404(Upload, pk=upload_id)
        busy = upload.status in (UploadStatus.CHECKING, UploadStatus.WRITING)
        return JsonResponse(
            {
                "status": upload.status,
                "label": upload.get_status_display(),
                "busy": busy,
                "error": upload.error,
                "next": None if busy else _step_url(upload),
            }
        )

    def review_view(self, request: HttpRequest, upload_id: int) -> HttpResponse:
        upload = get_object_or_404(
            Upload.objects.select_related("seller", "site_list"), pk=upload_id
        )
        if upload.status != UploadStatus.DONE:
            return HttpResponseRedirect(_step_url(upload))
        all_tabs = review.tabs(upload)
        tab = request.GET.get("tab") or review.first_tab(upload, all_tabs)
        if tab not in {t.key for t in all_tabs}:
            tab = all_tabs[0].key
        sort = request.GET.get("sort") or "gain"
        if sort not in review.SORTS:
            sort = "gain"
        hide_done = request.GET.get("all") != "1"
        done, need = review.progress(upload)
        context = {
            **self._context(
                request,
                f"Разбор: {upload.source_name} · {upload.prices_date:%d.%m.%Y}",
                step=4,
                upload=upload,
            ),
            "tabs": all_tabs,
            "tab": tab,
            "tab_note": review.TAB_NOTES.get(tab, ""),
            "decidable": tab in review.DECIDE,
            "sort": sort,
            # Без разницы с рабочей ценой «выгода» — порядок строк файла.
            "sorts": review.SORTS if tab in review.GAIN_GROUPS else review.FILE_SORTS,
            "hide_done": hide_done,
            "done": done,
            "need": need,
            "percent": round(done * 100 / need) if need else 100,
            "sites_url": _sites_url(upload),
            "data": service.issues(upload),
            "actions_url": _url("summary", upload)
            if upload.kind == UploadKind.COLLABORATOR_CATALOG
            else None,
            "can_decide": request.user.has_perm("sites.change_site"),
        }
        if tab == review.ISSUES:
            context["rows"] = []
            return TemplateResponse(request, "admin/sites/upload/review.html", context)
        if request.GET.get("domains") == "1":
            # «Скопировать все домены»: вся вкладка, со всех страниц, а не отмеченные.
            found = review.domains(upload, tab, hide_done=hide_done)
            return JsonResponse({"text": "\n".join(found), "count": len(found)})
        size = _int(request.GET.get(PER_PAGE_PARAM))
        size = size if size in PER_PAGE_CHOICES else review.PAGE_SIZE
        current, rows = review.page(
            upload,
            tab,
            sort=sort,
            hide_done=hide_done,
            number=_int(request.GET.get("p")) or 1,
            size=size,
        )
        # Ссылки страниц и размеров сохраняют вкладку, порядок и «показать разобранные».
        query = {"tab": tab, "sort": sort, **({} if hide_done else {"all": "1"})}
        context["page"] = current
        context["rows"] = [_row_context(row) for row in rows]
        context["page_query"] = urlencode({**query, PER_PAGE_PARAM: size})
        context["per_page_choices"] = [
            {
                "size": choice,
                "selected": choice == size,
                "query": urlencode({**query, PER_PAGE_PARAM: choice}),
            }
            for choice in PER_PAGE_CHOICES
        ]
        context["domains_url"] = "?" + urlencode({**query, "domains": "1"})
        # Выбранный размер страницы переживает смену вкладки и порядка.
        context["size_query"] = "" if size == review.PAGE_SIZE else f"&{PER_PAGE_PARAM}={size}"
        return TemplateResponse(request, "admin/sites/upload/review.html", context)

    def decide_view(self, request: HttpRequest, upload_id: int) -> JsonResponse:
        upload = get_object_or_404(Upload, pk=upload_id)
        if not request.user.has_perm("sites.change_site"):
            return JsonResponse({"error": "Нет прав менять цены площадок."}, status=403)
        try:
            payload = json.loads(request.body)
            action = payload["action"]
            ids = [int(pk) for pk in payload["items"]]
        except (ValueError, KeyError, TypeError):
            return JsonResponse({"error": "Неверный запрос."}, status=400)
        if action not in ("fix", "keep", *review.REMOVE_ACTIONS):
            return JsonResponse({"error": "Неизвестное действие."}, status=400)
        undo, problems = review.decide(upload, ids, action, author=request.user)
        if action in review.REMOVE_ACTIONS:
            # Публикация и вставка одной площадки — разные строки: уходят обе.
            ids = _site_items(upload, ids)
        return JsonResponse({**_after_decision(upload, ids, undo), "problems": problems})

    def undo_view(self, request: HttpRequest, upload_id: int) -> JsonResponse:
        upload = get_object_or_404(Upload, pk=upload_id)
        if not request.user.has_perm("sites.change_site"):
            return JsonResponse({"error": "Нет прав менять цены площадок."}, status=403)
        try:
            entries = json.loads(request.body)["undo"]
            items = [int(entry["item"]) for entry in entries]
        except (ValueError, KeyError, TypeError):
            return JsonResponse({"error": "Неверный запрос."}, status=400)
        sites = set(
            UploadItem.objects.filter(upload=upload, pk__in=items).values_list("site_id", flat=True)
        )
        review.undo([e for e in entries if int(e["site"]) in sites], author=request.user)
        return JsonResponse(_after_decision(upload, _site_items(upload, items), []))

    def _context(
        self, request: HttpRequest, title: str, *, step: int, upload: Upload | None = None
    ) -> dict[str, Any]:
        return {
            **self.admin_site.each_context(request),
            "title": title,
            "opts": self.model._meta,
            "upload": upload,
            "step": step,
            # Разбор есть только у прайса; у размещений и анкоров — итог.
            "steps": ["Файл", "Колонки", "Сводка до записи", "Разбор"]
            if upload is None
            or upload.kind in (UploadKind.PRICE_LIST, UploadKind.COLLABORATOR_CATALOG)
            else ["Файл", "Колонки", "Сводка до записи", "Записано"],
            # Шаг «Разбор» — ссылка, как только разбор открывается: до записи
            # `review_view` всё равно вернул бы на сводку (просьба 25.11.2026).
            "review_url": _url("review", upload)
            if upload is not None
            and upload.status == UploadStatus.DONE
            and upload.kind in (UploadKind.PRICE_LIST, UploadKind.COLLABORATOR_CATALOG)
            else None,
        }


def _cents(value: str) -> int | None:
    """«30», «30,50», «1 200» → центы; пусто, не число или меньше нуля — None."""
    text = value.replace("\u202f", "").replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    if not amount.is_finite() or not 0 <= amount <= Decimal("21474836.47"):
        return None
    return int((amount * 100).quantize(Decimal(1), ROUND_HALF_UP))


def _amount(cents: int | None) -> str:
    if cents is None:
        return ""
    units, rest = divmod(cents, 100)
    return f"{units}" if rest == 0 else f"{units},{rest:02d}"


def _answer(
    request: HttpRequest, upload: Upload, *, error: str | None = None, status: int = 200
) -> HttpResponse:
    """Ответ кнопки: странице — JSON с адресом опроса, без скрипта — переход и сообщение."""
    if request.headers.get(AJAX_HEADER) == "1":
        if error:
            return JsonResponse({"error": error}, status=status if status != 200 else 400)
        return JsonResponse({"state_url": _url("state", upload)})
    if error:
        messages.warning(request, error)
    return HttpResponseRedirect(_url("summary", upload))


def _catalog_context(upload: Upload) -> dict[str, Any]:
    """Кнопки каталога: что уже в базе, сколько новых, фильтры с облачками, история нажатий."""
    count = filters.count_new(upload, {})
    previous = Upload.objects.filter(
        kind=UploadKind.COLLABORATOR_CATALOG, result__isnull=False
    ).order_by("-created_at", "-pk")[:10]
    # Своя загрузка — первой: её фильтры свежее всех.
    ordered = [upload, *[u for u in previous if u.pk != upload.pk]]
    chips = filters.suggestions(ordered)
    choices = filters.choices(upload)
    fields = [
        {
            "key": field.key,
            "label": field.label,
            "kind": field.kind,
            "unit": field.unit,
            "chips": chips[field.key],
            "choices": choices.get(field.key, []),
        }
        for field in filters.FIELDS
    ]
    runs = []
    for run in reversed((upload.result or {}).get("runs", [])):
        action = service.Action(run.get("action", "all"))
        counts = run.get("counts") or {}
        runs.append(
            {
                "label": action.label,
                "at": dt.datetime.fromisoformat(run["at"]) if run.get("at") else None,
                "parts": _withdraw_text(counts)
                if action == service.Action.WITHDRAW
                else ", ".join(Part(p).short for p in run.get("parts", [])),
                "filter_text": run.get("filter_text") or "",
                "sites": run.get("sites", 0),
                "created": (run.get("counts") or {}).get("sites_created", 0),
                "decide": (run.get("counts") or {}).get("needs_decision", 0),
            }
        )
    # Итог последнего «Обновить в базе» рядом с кнопкой: у неё, в отличие от
    # двух других, счётчик не обнуляется — по экрану не видно, что она
    # сработала (просьба 25.11.2026).
    known_done: dict[str, Any] | None = None
    for run in (upload.result or {}).get("runs", []):
        done_action = service.Action(run.get("action", "all"))
        if done_action not in (service.Action.KNOWN, service.Action.ALL):
            continue
        counts = run.get("counts") or {}
        known_done = {
            "at": dt.datetime.fromisoformat(run["at"]) if run.get("at") else None,
            "sites": run.get("sites", 0),
            "prices": counts.get("offers_created", 0) + counts.get("offers_updated", 0),
            "cards": counts.get("sites_updated", 0),
            "decide": counts.get("needs_decision", 0),
        }
    return {
        "new_total": count.total,
        "known_total": (upload.summary or {}).get("known", 0),
        "known_done": known_done,
        # Кого в файле нет (ADR-068). Сводка, посчитанная до этой доработки, блока
        # не знает — тогда цифры появятся после «Пересчитать сводку».
        "absent": (upload.summary or {}).get("absent"),
        "fields": fields,
        "fields_data": [
            {k: f[k] for k in ("key", "kind", "unit", "chips", "choices")} for f in fields
        ],
        "parts": [(p.value, p.label) for p in Part],
        "runs": runs,
    }


def _withdraw_text(counts: dict[str, Any]) -> str:
    """Строка истории каталога о снятии с продажи: что именно сделала кнопка."""
    if counts.get("refused_partial"):
        return "не снято: похоже на выгрузку с фильтром"
    text = f"снято с продажи: {counts.get('sites_withdrawn', 0)}"
    if counts.get("working_cleared"):
        text += f", рабочая цена снята: {counts['working_cleared']}"
    if counts.get("skipped_frozen"):
        text += f", не тронуты (заявка в работе): {counts['skipped_frozen']}"
    return text


def _last_choice(request: HttpRequest) -> dict[str, Any]:
    """Начальные значения формы — как в прошлой загрузке этого человека (E1-09).

    Тип файла и страна выгрузки — те же, что в прошлый раз: подряд обычно грузят
    одно и то же. Продукт — рабочий (ADR-057). Продавца не подставляем: прайс
    чужого продавца под прошлым именем молча привязал бы цены не к тому.
    """
    initial: dict[str, Any] = {}
    product = working_product_id(request)
    if product is not None:
        initial["product"] = product
    # Кнопка «Загрузить файл анкоров» на странице «Анкоры» — сразу этот тип.
    asked = request.GET.get("kind")
    if asked in UploadKind.values:
        initial["kind"] = asked
        # Продавец подставляется только по явной ссылке из его карточки.
        if asked == UploadKind.PRICE_LIST:
            try:
                seller_id = int(request.GET.get("seller", ""))
            except ValueError:
                pass
            else:
                seller = Seller.objects.filter(pk=seller_id, is_collaborator=False).first()
                if seller is not None:
                    initial["seller"] = seller.pk
        if (request.GET.get("product") or "").isdigit():
            initial["product"] = int(request.GET["product"])
        # Со страницы «Анкоры» — регион открытого там списка (ADR-075).
        if countries.is_known(request.GET.get("anchor_country") or ""):
            initial["anchor_country"] = request.GET["anchor_country"].lower()
        # Со страницы «Безанкоры» — файл безанкорки на открытом там языке (ADR-086).
        if request.GET.get("anchor_mode") == anchors.Mode.NAKED:
            initial["anchor_mode"] = anchors.Mode.NAKED.value
            if request.GET.get("anchor_language") in LANGUAGE_NAMES:
                initial["anchor_language"] = request.GET["anchor_language"]
        return initial
    last = (
        Upload.objects.filter(author_id=request.user.pk)
        .order_by("-created_at", "-pk")
        .only("kind", "country")
        .first()
    )
    if last is None:
        return initial
    initial["kind"] = last.kind
    if last.kind == UploadKind.AHREFS_BATCH:
        initial["country"] = last.country or ""
    if last.kind == UploadKind.ANCHORS and last.country:
        initial["anchor_country"] = last.country
    return initial


def _list_param(upload: Upload) -> str:
    """«К анкорам» после загрузки — на список её региона, если он уже есть (ADR-075)."""
    if upload.product_id is None:
        return ""
    found = AnchorList.objects.filter(
        product_id=upload.product_id, country=upload.country or DEFAULT_REGION
    ).first()
    return f"&list={found.pk}" if found is not None else ""


def _start_check(upload: Upload) -> None:
    upload.run_id = new_run_id()
    upload.save(update_fields=["run_id"])
    service.start(upload, UploadStatus.CHECKING)
    with bind_run_id(upload.run_id):
        upload_check.delay(upload.pk)


def _site_items(upload: Upload, ids: list[int]) -> list[int]:
    """Все строки загрузки у площадок этих строк."""
    sites = UploadItem.objects.filter(upload=upload, pk__in=ids).values("site_id")
    return list(
        UploadItem.objects.filter(upload=upload, site_id__in=sites).values_list("pk", flat=True)
    )


def _after_decision(upload: Upload, ids: list[int], undo: list[dict[str, Any]]) -> dict[str, Any]:
    done, need = review.progress(upload)
    return {
        "rows": {str(pk): state for pk, state in review.row_states(ids).items()},
        "undo": undo,
        "done": done,
        "need": need,
        "tabs": {t.key: t.badge for t in review.tabs(upload)},
    }


def _row_context(row: review.Row) -> dict[str, Any]:
    item = row.item
    ref = item.ref_price
    return {
        "row": row,
        "item": item,
        "domain": item.site.domain,
        "card_url": card_url(item.site_id),
        "service": item.price.get_placement_type_display(),
        "price_html": price_html(row.price),
        "ref_html": price_html(row.ref) if row.ref is not None else None,
        "ref_seller": ref.seller.name if ref is not None else "",
        "ref_service": ref.get_placement_type_display() if ref is not None else "",
        "writing_html": writing_html(ref.writing_cents, ref.currency) if ref is not None else "",
        "gray_text": money(item.price.gray_cents, item.price.currency),
        "delta_html": delta_html(row.change) if row.ref is not None else None,
        "metrics_mark": seller_mark(row.metrics_seller) if row.metrics_seller else "",
    }


def _url(step: str, upload: Upload) -> str:
    return reverse(f"admin:sites_upload_{step}", args=[upload.pk])


def _step_url(upload: Upload) -> str:
    """Куда ведёт загрузка: на шаг, где она сейчас. Каталог — на кнопки записи.

    Разбор есть только у прайса; размещения после записи — итог на шаге сводки.
    """
    if upload.status == UploadStatus.DONE and upload.kind == UploadKind.PRICE_LIST:
        return _url("review", upload)
    if upload.kind == UploadKind.COLLABORATOR:
        # Не файл, а действие экрана сверки (E11-01): его последние действия.
        return reverse("admin:collaborator") + "#journal"
    if upload.status == UploadStatus.NEW and service.has_columns_step(upload):
        return _url("columns", upload)
    return _url("summary", upload)


def _sites_url(upload: Upload) -> str:
    base = reverse("admin:sites_productsitelatest_changelist")
    return f"{base}?list={upload.site_list_id}" if upload.site_list_id else base


def _chosen_field(request: HttpRequest, key: str) -> str:
    """Куда записать колонку: снятая галочка «грузить» — «не загружать».

    Галочка есть у каждой колонки шага «Колонки», у пустых — скрытым полем:
    нет её в запросе — значит, человек снял её сам.
    """
    if f"load:{key}" not in request.POST:
        return "skip"
    return request.POST.get(f"field:{key}", "extra")


def _confidence_class(confidence: Confidence) -> str:
    return {
        Confidence.SURE: "seo-down",
        Confidence.LIKELY: "seo-up",
        Confidence.REMEMBERED: "seo-down",
        Confidence.CHOSEN: "seo-info",
    }.get(confidence, "")


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value else None
    except ValueError:
        return None


def card_url(site_id: int) -> str:
    """Карточка площадки — панелью справа по ссылке с data-panel (seo/panel.js)."""
    return reverse("admin:sites_site_card", args=[site_id])
