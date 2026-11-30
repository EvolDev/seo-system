"""Тестовый стенд: что на нём отключено и как система об этом говорит (ADR-085).

Стенд — копия системы с данными прода, чтобы проверять новое и показывать
коллегам, никому не мешая (`deploy/stand/`, настройки `config/settings/stand.py`).
Вне стенда этот модуль ничего не меняет: `QUEUE_ALLOWED_TASKS` пуст — можно всё,
`STAND` выключен — ни плашки, ни скрипта.

**Фоновые задачи.** На стенде можно ставить только задачи из
`QUEUE_ALLOWED_TASKS` (загрузки файлов). Остальные ходят во внешние API — Serper,
Collaborator, ЕЦБ — или работают по расписанию, и на стенде им не место: ключей
нет, а расход и следы во внешних системах — настоящие. Запрет проверяет базовый
класс задач при постановке в очередь (`QueueTask.apply_async`) — до того, как
что-то уйдёт в Redis, — и ещё раз воркер, если задача всё же пришла.

**Окно.** Кнопка, которая ставит отключённую задачу, получает `TaskDisabled`.
`StandMiddleware` превращает её в ответ: запросу скрипта — JSON с `error` и
`stand`, по нему скрипт показывает окно (`seo/stand.js`); обычной странице —
сообщение и возврат туда, откуда пришли, а окно по сообщению рисует тот же
скрипт.

**Чужие адреса.** Снаружи стенд виден через Caddy прода на порту 8443
(`deploy/Caddyfile`). Путь стенда Caddy прода не знает — и не должен: стенд
говорит сам. На любой адрес вне своего пути он отвечает пустым ответом с
заголовком `X-Seo-Abort`, и Caddy обрывает соединение, как у прода.

**Шапка.** `{% stand_head %}` — имя cookie CSRF для наших скриптов (у стенда своё)
и, на стенде, его скрипт и стили; `{% stand_plate %}` — плашка «Тестовый стенд» с
тем, откуда данные (файл-отметка, его пишет `manage.py stand prepare`).
"""

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from django import template
from django.conf import settings
from django.contrib import messages
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import SafeString

from config.assets import versioned

logger = logging.getLogger(__name__)
register = template.Library()

# Что делает задача — словами для окна; неизвестная — «эта фоновая задача».
TASK_LABELS = {
    "check_indexation": "Проверка индексации",
    "check_url_indexation": "Проверка адреса в индексе",
    "indexation_schedule_run": "Проверка индексации по расписанию",
    "indexation_alerts": "Сводка «не в индексе»",
    "collaborator_refresh": "Обновление сделок из Collaborator",
    "exchange_rates_update": "Курсы валют ЕЦБ",
    "system_health": "Проверка здоровья прода",
    "heartbeat": "Пульс очереди",
}
# Заголовок ответа: запрос упёрся в отключённую задачу (для скриптов) и
# «оборвать соединение» (для Caddy прода перед стендом).
DISABLED_HEADER = "X-Seo-Stand"
ABORT_HEADER = "X-Seo-Abort"
# Отметка «откуда данные» — в папке загрузок: её перезаливают вместе с базой.
DATA_MARK = ".stand-data"


class TaskDisabled(Exception):
    """Задачу на этом стенде ставить нельзя."""

    def __init__(self, task_name: str) -> None:
        self.task_name = task_name
        super().__init__(disabled_text(task_name))


def disabled_text(task_name: str) -> str:
    label = TASK_LABELS.get(task_name, "Эта фоновая задача")
    return (
        f"Это тестовый стенд — здесь отключено: {label}. Работают только загрузки"
        " файлов; всё, что ходит во внешние сервисы или по расписанию, — на проде."
    )


def allowed(task_name: str) -> bool:
    names: frozenset[str] | None = settings.QUEUE_ALLOWED_TASKS
    return names is None or task_name in names


def ensure_allowed(task_name: str) -> None:
    """Бросает `TaskDisabled`, если задачу здесь ставить нельзя."""
    if not allowed(task_name):
        raise TaskDisabled(task_name)


def _wants_json(request: HttpRequest) -> bool:
    return (
        "application/json" in request.headers.get("Accept", "")
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
    )


def _inside(path: str) -> bool:
    """Адрес — под путём системы (или проверка контейнера)."""
    root = f"/{settings.URL_ROOT}"
    return path == "/healthz" or path.startswith(root) or path == root.rstrip("/")


class StandMiddleware:
    """Окно вместо ошибки для отключённых задач; на стенде — обрыв чужих адресов."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if settings.STAND and not _inside(request.path):
            # 204, а не 404: ответ до человека не дойдёт (Caddy обрывает), а 404
            # Django пишет в журнал — браузер спрашивает /favicon.ico на каждой странице.
            response = HttpResponse(status=204)
            response[ABORT_HEADER] = "1"
            return response
        return self.get_response(request)

    def process_exception(self, request: HttpRequest, error: Exception) -> HttpResponse | None:
        if not isinstance(error, TaskDisabled):
            return None
        logger.info("задача отключена на стенде", extra={"task": error.task_name})
        response: HttpResponse
        if _wants_json(request):
            # 200, а не 4xx: это ответ человеку, браузер не пишет его в консоль ошибкой.
            response = JsonResponse({"error": str(error), "stand": True})
        else:
            messages.warning(request, str(error), extra_tags="seo-stand-off")
            response = HttpResponseRedirect(_back(request))
        response[DISABLED_HEADER] = "disabled"
        return response


def _back(request: HttpRequest) -> str:
    """Куда вернуть после отказа: откуда пришли, если это наш же адрес."""
    referer = request.headers.get("Referer", "")
    host = request.get_host()
    if referer and f"//{host}/" in referer:
        return referer
    return f"/{settings.URL_ROOT}"


# --- Шапка ---------------------------------------------------------------------


def data_mark() -> dict[str, Any] | None:
    """Откуда данные стенда: {"source": "прод на 30.11 23:40", "at": "когда залиты"} или None."""
    path = Path(settings.UPLOADS_DIR) / DATA_MARK
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def write_data_mark(source: str) -> None:
    path = Path(settings.UPLOADS_DIR) / DATA_MARK
    path.parent.mkdir(parents=True, exist_ok=True)
    mark = {"source": source, "at": timezone.now().isoformat()}
    path.write_text(json.dumps(mark, ensure_ascii=False), encoding="utf-8")


def data_text() -> str:
    """«данные: прод на 30.11 23:40» — для плашки; откуда и на когда пишет пульт."""
    mark = data_mark()
    if not mark:
        return "данные не загружены"
    return f"данные: {mark.get('source') or '?'}"


@register.simple_tag
def stand_head() -> SafeString:
    csrf = format_html('<meta name="seo-csrf-cookie" content="{}">', settings.CSRF_COOKIE_NAME)
    if not settings.STAND:
        return csrf
    return format_html(
        '{}<link rel="stylesheet" href="{}"><script src="{}" defer></script>',
        csrf,
        versioned("seo/stand.css"),
        versioned("seo/stand.js"),
    )


@register.simple_tag
def stand_plate() -> SafeString:
    if not settings.STAND:
        return SafeString("")
    return format_html(
        '<span class="seo-stand-plate" title="Копия системы для проверок: что меняете здесь,'
        ' на прод не попадает">Тестовый стенд <small>{}</small></span>',
        data_text(),
    )
