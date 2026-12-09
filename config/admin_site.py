"""Сайт админки: меню по работе человека, а не по приложениям Django (E9-08).

Штатно Django строит меню из приложений: «Площадки» — все таблицы блока 1
вперемешку, рабочий экран рядом со снапшотами. Здесь пункты собраны в группы
по тому, что человек делает: работает со списком, заглядывает в справочник,
меняет настройки. Служебные таблицы — отдельной группой, свёрнутой по
умолчанию (config/templates/admin/base_site.html).

Подключение — штатное: `SeoAdminConfig` стоит в INSTALLED_APPS вместо
django.contrib.admin, и `admin.site` во всём проекте — `SeoAdminSite`.
"""

from typing import Any

from django.conf import settings
from django.contrib import admin
from django.contrib.admin.apps import AdminConfig
from django.contrib.auth.signals import user_logged_in
from django.db.models import Count, Q, Sum
from django.http import HttpRequest
from django.template.response import TemplateResponse
from django.urls import URLPattern, URLResolver, path, reverse
from django.views.decorators.http import require_http_methods, require_POST

from config.session_refresh import mark_login

# «Экономика» — свой экран, не таблица: пункт меню собирается в get_app_list.
ECONOMICS = ("placements", "economics")
# «Сверка с Collaborator» (E11-01) — тоже свой экран.
COLLABORATOR = ("placements", "collaborator")
# «Плагины» (ADR-084) — расширение браузера с кнопкой «Скачать», тоже свой экран.
PLUGINS = ("sites", "plugins")

# Группы меню: (название, код группы, [(приложение, модель)]). Порядок — как в меню.
MENU: list[tuple[str, str, list[tuple[str, str]]]] = [
    (
        "Работа",
        "work",
        [
            ("sites", "productsitelatest"),
            ("sites", "upload"),
            ("placements", "placement"),
            COLLABORATOR,
            ("placements", "invoice"),
            ECONOMICS,
            PLUGINS,
        ],
    ),
    (
        "Справочники",
        "reference",
        [
            ("sites", "site"),
            ("sites", "seller"),
            ("content", "copywriter"),
            ("sites", "sitelist"),
            ("sites", "product"),
            ("keywords", "keywordcoverage"),
            ("keywords", "nakedcoverage"),
            ("sites", "productrefdomain"),
        ],
    ),
    # Группы — без экрана: группы ролей ведёт код (apps/workspace/roles.py, ADR-078).
    ("Настройки", "settings", [("content", "domainsetting"), ("auth", "user")]),
    (
        "Служебное",
        "service",
        [
            ("sites", "productsite"),
            ("sites", "sitemetric"),
            ("sites", "siteprice"),
            ("sites", "exchangerate"),
            ("sites", "grayscan"),
            ("sites", "siteaudit"),
            ("keywords", "keyword"),
            ("keywords", "anchorlist"),
            ("keywords", "keywordposition"),
            ("observability", "taskrun"),
            ("observability", "backuprun"),
            ("observability", "apiusage"),
        ],
    ),
]
WORK = "work"
SERVICE = "service"
# Не в меню: строки рабочих списков открываются из списка («Площадки списка»),
# тема оформления меняется расцветками, а не таблицей.
HIDDEN = {("sites", "sitelistitem"), ("admin_interface", "theme")}


class SeoAdminSite(admin.AdminSite):
    site_header = site_title = "SEO-система"
    index_title = "Главная"
    # «Открыть сайт» в шапке: публичного сайта у системы нет.
    site_url = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Неверные пароли подряд закрывают вход на время (ADR-081). Импорт здесь:
        # модуль сайта грузится вместе с приложениями, до моделей, а форма входа
        # тянет модель пользователя.
        from config.login_limit import LimitedLoginForm

        self.login_form = LimitedLoginForm

    def has_permission(self, request: HttpRequest) -> bool:
        # Вход с кодом (ADR-081): без кода админки нет, даже если адрес забыли в
        # RequireOTPMiddleware. Импорт здесь — по той же причине, что выше.
        from config.otp import is_verified

        if not super().has_permission(request):
            return False
        return not settings.LOGIN_OTP_REQUIRED or is_verified(request.user)

    def get_app_list(
        self, request: HttpRequest, app_label: str | None = None
    ) -> list[dict[str, Any]]:
        apps = super().get_app_list(request, app_label)
        if app_label is not None:
            # Страница одного приложения (/admin/sites/) — штатная.
            return apps
        models = {
            (app["app_label"], model["object_name"].lower()): model
            for app in apps
            for model in app["models"]
        }
        if request.user.has_perm("placements.view_placement"):
            for key, name, object_name, url_name in (
                (ECONOMICS, "Экономика", "Economics", "admin:economics"),
                (COLLABORATOR, "Сверка с Collaborator", "Collaborator", "admin:collaborator"),
            ):
                models[key] = {
                    "name": name,
                    "object_name": object_name,
                    "admin_url": reverse(url_name),
                    "view_only": True,
                    "add_url": None,
                    "perms": {"view": True},
                }
        # Импорт здесь: модуль сайта читается вместе с приложением админки, раньше моделей.
        from apps.sites import plugins_view

        if request.user.has_perm(plugins_view.PERMISSION):
            models[PLUGINS] = {
                "name": "Плагины",
                "object_name": "Plugins",
                "admin_url": reverse("admin:plugins"),
                "view_only": True,
                "add_url": None,
                "perms": {"view": True},
            }
        groups: list[dict[str, Any]] = []
        placed = set(HIDDEN)
        for name, code, keys in MENU:
            placed.update(keys)
            group_models = [models[key] for key in keys if key in models]
            groups.append({"name": name, "app_label": code, "models": group_models})
        # Зарегистрированное позже и не попавшее в MENU — в «Служебное», чтобы
        # новая таблица не пропала из меню молча.
        rest = [model for key, model in models.items() if key not in placed]
        groups[-1]["models"].extend(sorted(rest, key=lambda model: str(model["name"])))
        result = []
        for group in groups:
            if not group["models"]:
                continue
            # Заголовок группы ведёт на её первый экран: своей страницы у группы нет.
            first = group["models"][0]
            group["app_url"] = first.get("admin_url") or first.get("view_only_url") or ""
            group["has_module_perms"] = True
            result.append(group)
        return result

    def get_urls(self) -> list[URLPattern | URLResolver]:
        # «Мои фильтры» над колонкой фильтров любого списка (E9-10, ADR-050) —
        # не у одной модели, поэтому адреса у сайта. Импорт здесь: модуль сайта
        # загружается вместе с приложением админки, раньше моделей.
        from apps.placements import economics_view
        from apps.placements.collaborator import views as collaborator
        from apps.sites import plugins_view
        from apps.workspace import views
        from config import otp

        own = [
            # Вход с кодом (ADR-081): после пароля, поэтому без admin_view — он
            # пустил бы только того, кто код уже ввёл.
            path("otp/", otp.verify_view, name="otp_verify"),
            path("otp/setup/", otp.setup_view, name="otp_setup"),
            path("otp/logout/", otp.logout_view, name="otp_logout"),
            # Экономика: бюджет, траты, план и ссылки по месяцам (Работа → Экономика).
            path("economics/", self.admin_view(economics_view.view), name="economics"),
            # Сверка с Collaborator (E11-01): экран, «Обновить из Collaborator», действия.
            path("collaborator/", self.admin_view(collaborator.page_view), name="collaborator"),
            # Плагины (ADR-084): расширение браузера — страница и архив для скачивания.
            path("plugins/", self.admin_view(plugins_view.page), name="plugins"),
            path(
                "plugins/<slug:code>/download/",
                self.admin_view(plugins_view.download),
                name="plugin_download",
            ),
            path(
                "collaborator/refresh/",
                self.admin_view(require_POST(collaborator.refresh_view)),
                name="collaborator_refresh",
            ),
            path(
                "collaborator/refresh/status/",
                self.admin_view(collaborator.refresh_status_view),
                name="collaborator_refresh_status",
            ),
            path(
                "collaborator/fill/",
                self.admin_view(require_POST(collaborator.fill_view)),
                name="collaborator_fill",
            ),
            path(
                "collaborator/take/",
                self.admin_view(require_POST(collaborator.take_view)),
                name="collaborator_take",
            ),
            path(
                "collaborator/keep/",
                self.admin_view(require_POST(collaborator.keep_view)),
                name="collaborator_keep",
            ),
            path(
                "saved-filters/save/",
                self.admin_view(require_POST(views.save_view)),
                name="saved_filters_save",
            ),
            path(
                "saved-filters/<int:pk>/delete/",
                self.admin_view(require_POST(views.delete_view)),
                name="saved_filters_delete",
            ),
            path(
                "saved-filters/<int:pk>/restore/",
                self.admin_view(require_POST(views.restore_view)),
                name="saved_filters_restore",
            ),
            # Рабочий продукт в шапке (E9-12, ADR-057).
            path(
                "working-product/",
                self.admin_view(require_POST(views.working_product_view)),
                name="working_product",
            ),
            # Свёрнутые разделы карточки площадки (E9-13, ADR-058).
            path(
                "card-sections/",
                self.admin_view(require_POST(views.card_sections_view)),
                name="card_sections",
            ),
            # Блокировка правки площадки и размещений (ADR-077): GET — чья, POST — взять,
            # продлить, снять.
            path(
                "edit-lock/",
                self.admin_view(require_http_methods(["GET", "POST"])(views.edit_lock_view)),
                name="edit_lock",
            ),
        ]
        return own + super().get_urls()

    def index(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> TemplateResponse:
        # Главная — вход в работу, а не список всех таблиц: карточки экранов
        # группы «Работа» с парой чисел, ниже — остальные группы меню и «Что нового».
        groups = self.get_app_list(request)
        work = next((group for group in groups if group["app_label"] == WORK), None)
        # Статистика размещений и трат по месяцам (E1-14): модуль — внутри функции,
        # этот читается до того, как готовы модели.
        from apps.placements import home
        from config import user_docs

        context = {
            # «Плагины» на главную не выходят: расширение ставят один раз (ADR-084).
            "home_cards": _home_cards([m for m in work["models"] if m["object_name"] != "Plugins"])
            if work
            else [],
            "home_app_list": [group for group in groups if group["app_label"] != WORK],
            # «Что нового» — верхний раздел журнала изменений (E9-07).
            "whats_new": user_docs.whats_new(),
            **home.context(request),
            **(extra_context or {}),
        }
        return super().index(request, context)


def _number(value: int) -> str:
    """1978 -> «1 978»: разряды через узкий неразрывный пробел, как в списках."""
    return f"{value:,}".replace(",", "\u202f")


def _home_cards(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Карточки главной — по пунктам группы «Работа», в том же порядке."""
    # Внутри функции: модуль читается до того, как готовы модели (см. _home_numbers).
    from apps.sites.offers import money

    numbers = _home_numbers()
    product, site_list = numbers.get("product"), numbers.get("site_list")
    notes: dict[str, tuple[str, str]] = {}
    if product is not None:
        where = f"{product}" + (f", список «{site_list}»" if site_list else "")
        notes = {
            "productsitelatest": (
                _number(numbers["sites"]),
                f"{where} · не разобрано: {_number(numbers['undecided'])}",
            ),
            "placement": (
                _number(numbers["published"]),
                f"опубликовано · в работе: {_number(numbers['in_progress'])}",
            ),
        }
    notes["upload"] = (
        _number(numbers.get("review_pending", 0)),
        "предложений ждут разбора",
    )
    # Счета от продукта не зависят: к оплате — выставленные, суммы по валютам (E1-14).
    due = numbers.get("invoices_due", {})
    notes["invoice"] = (
        _number(sum(count for count, _cents in due.values())),
        " + ".join(money(cents, currency) for currency, (_count, cents) in sorted(due.items()))
        + (" " if due else "")
        + "к оплате",
    )
    if any(model["object_name"] == "Economics" for model in models):
        from apps.placements import economics_view

        notes["economics"] = economics_view.home_card(product)
    if any(model["object_name"] == "Collaborator" for model in models):
        from apps.placements.collaborator.views import home_card

        notes["collaborator"] = home_card()
    cards = []
    for model in models:
        value, note = notes.get(model["object_name"].lower(), ("", ""))
        url = model.get("admin_url") or model.get("view_only_url")
        cards.append({"name": model["name"], "url": url, "value": value, "note": note})
    return cards


def _home_numbers() -> dict[str, Any]:
    """Цифры для карточек главной: продукт по умолчанию и самый новый список."""
    # Модели — внутри функции: этот модуль читается при загрузке приложений,
    # до того как модели готовы.
    from apps.placements.models import Invoice, InvoiceStatus, Placement, PlacementStatus
    from apps.sites.models import Product, ProductSite, SiteList, SiteStatus, UploadItem

    product = Product.objects.filter(is_active=True).order_by("pk").first()
    site_list = SiteList.objects.order_by("-created_at", "-pk").first()
    numbers: dict[str, Any] = {"product": product, "site_list": site_list}
    numbers["review_pending"] = UploadItem.objects.filter(
        needs_decision=True, price__reviewed_at__isnull=True
    ).count()
    due = (
        Invoice.objects.filter(status=InvoiceStatus.ISSUED)
        .values("currency")
        .annotate(count=Count("pk"), cents=Sum("amount_cents"))
        .order_by("currency")
    )
    numbers["invoices_due"] = {row["currency"]: (row["count"], row["cents"]) for row in due}
    if product is None:
        return numbers
    # Строки «Площадок» — это строки product_sites у неудалённых площадок; считать
    # по таблице, а не по представлению: на 45 000 площадок каталога представление
    # считало бы эти два числа полсекунды (E1-08).
    rows = ProductSite.objects.filter(product_id=product.pk, site__is_deleted=False)
    if site_list is not None:
        rows = rows.filter(site_id__in=site_list.items.values("site_id"))
    numbers.update(
        rows.aggregate(sites=Count("pk"), undecided=Count("pk", filter=Q(status=SiteStatus.NEW)))
    )
    in_progress = [
        PlacementStatus.IN_WORK,
        PlacementStatus.ORDERED,
        PlacementStatus.WRITING,
        PlacementStatus.WRITING,
    ]
    numbers.update(
        Placement.objects.filter(product=product).aggregate(
            published=Count("pk", filter=Q(status=PlacementStatus.PLACED)),
            in_progress=Count("pk", filter=Q(status__in=in_progress)),
        )
    )
    return numbers


class SeoAdminConfig(AdminConfig):
    default_site = "config.admin_site.SeoAdminSite"

    def ready(self) -> None:
        super().ready()
        user_logged_in.connect(mark_login, dispatch_uid="seo-session-refresh")
        # Телефоны и запасные коды (ADR-081) — не экран: в админке их видно было
        # бы с секретом и кодами. Сброс — в карточке пользователя.
        from django_otp.plugins.otp_static.models import StaticDevice
        from django_otp.plugins.otp_totp.models import TOTPDevice

        for model in (TOTPDevice, StaticDevice):
            if admin.site.is_registered(model):
                admin.site.unregister(model)
