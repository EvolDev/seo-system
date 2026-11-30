"""Общие настройки Django для всех окружений.

Всё, что различается между машинами, — из переменных окружения
(`docs/13-CONFIG.md` §1). Модуль окружения (`local.py`, `prod.py`)
импортирует отсюда всё и дописывает своё; выбирает его `DJANGO_ENV`
через `config.env.settings_module()`.
"""

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from celery.schedules import crontab

from config.env import env_bool, env_int, env_list, env_str
from config.logs import logging_config
from config.sentry import init_sentry

# Корень проекта: config/settings/base.py → три уровня вверх.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = env_str("DJANGO_SECRET_KEY")
DEBUG = env_bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS")

INSTALLED_APPS = [
    # Тема админки Admin Interface (ADR-038): до django.contrib.admin, чтобы
    # её шаблоны перекрыли штатные; colorfield — поля цветов её модели темы.
    "admin_interface",
    "colorfield",
    # Штатная админка со своим сайтом: меню по работе человека (config/admin_site.py).
    "config.admin_site.SeoAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Поля Postgres (ArrayField) и их формы в админке.
    "django.contrib.postgres",
    # Фильтр диапазона в списках админки: поля «С» и «До» (DR, трафик).
    "rangefilter",
    # Названия стран по-русски — выбор страны выгрузки Ahrefs и региона (ADR-045).
    # Моделей нет; в INSTALLED_APPS — чтобы Django нашёл переводы названий.
    "django_countries",
    # Свои приложения — по доменам, не по слоям (ADR-024).
    "apps.sites",
    "apps.placements",
    "apps.keywords",
    "apps.content",
    "apps.observability",
    "apps.integrations",
    # Личное у каждого пользователя — не домен линкбилдинга (ADR-050).
    "apps.workspace",
    # Вход с кодом из Google Authenticator (ADR-081, config/otp.py): телефон
    # человека (TOTP) и запасные коды.
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Вход с кодом (ADR-081): чем подтверждён вход в этой сессии, и без кода —
    # только страницы кода и выход (config/otp.py).
    "django_otp.middleware.OTPMiddleware",
    "config.otp.RequireOTPMiddleware",
    # Сессия — 14 дней от последнего захода, а не от входа (ADR-081).
    "config.session_refresh.SessionRefreshMiddleware",
    # Кто и откуда меняет статусы — для истории статусов (ADR-049). После
    # AuthenticationMiddleware: ему нужен request.user.
    "config.changes.ChangeContextMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Задача, отключённая на тестовом стенде, — окно «здесь отключено», а не
    # ошибка (ADR-085). Вне стенда ничего не делает. После MessageMiddleware:
    # обычной странице он оставляет сообщение.
    "config.stand.StandMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Шаблоны уровня проекта: переопределения админки (шапка, расцветки).
        "DIRS": [BASE_DIR / "config" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
            # {% asset %} — адрес нашей статики с версией (config/assets.py).
            # {% export_tools cl %} — окно выгрузки над списком (config/export_tags.py).
            # {% screen_help %} — кнопка «?» со справкой по экрану (config/user_docs.py).
            # {% status_bar cl %} — статус и «Период ▾» над списком (ADR-073).
            "libraries": {
                "seo_assets": "config.assets",
                "seo_export": "config.export_tags",
                "seo_docs": "config.user_docs",
                "seo_status": "apps.placements.status_tags",
                "seo_search": "apps.sites.search_tags",
                "seo_stand": "config.stand",
            },
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES: dict[str, dict[str, Any]] = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": env_str("POSTGRES_HOST"),
        "PORT": env_str("POSTGRES_PORT", default="5432"),
        "NAME": env_str("POSTGRES_DB"),
        "USER": env_str("POSTGRES_USER"),
        "PASSWORD": env_str("POSTGRES_PASSWORD"),
        # JIT Postgres компилирует «дорогой» запрос в машинный код. Для
        # запросов админки компиляция дольше самого запроса: «Площадки» на
        # 40 000 площадок — 3,5 с с JIT и 1,8 с без него (E1-07).
        "OPTIONS": {"options": "-c jit=off"},
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ru"
# Интерфейс только на русском. С одним языком тема админки не показывает
# свой переключатель языков (ADR-038).
LANGUAGES = [("ru", "Русский")]
TIME_ZONE = env_str("TIME_ZONE", default="Europe/Moscow")
USE_I18N = True
USE_TZ = True

# --- Бэкапы (E10-03, ADR-081) ---
# Бэкапы делает контейнер backup прода (deploy/backup/), приложение раз в час
# проверяет, что свежие есть (apps/observability/health.py). Локально их нет.
BACKUP_MONITOR = env_bool("BACKUP_MONITOR", default=False)
# Второе хранилище ночной копии — Cloudflare R2 (уточнение ADR-081 от 12.11.2026):
# выключено — копия и проверка только в B2, бэкапов R2 проверка здоровья не ждёт.
BACKUP_R2_ENABLED = env_bool("BACKUP_R2_ENABLED", default=False)
# Полный снимок, ночной дамп и файлы загрузок старше стольких часов — беда.
BACKUP_MAX_AGE_HOURS = env_int("BACKUP_MAX_AGE_HOURS", default=26)
# Проверка восстановления старше стольких дней — беда (идёт раз в неделю).
RESTORE_TEST_MAX_AGE_DAYS = env_int("RESTORE_TEST_MAX_AGE_DAYS", default=8)
# Изменения базы не уходили в архив дольше — беда: пульс очереди пишет в базу
# раз в час, и файл архива уходит не реже.
WAL_ARCHIVE_MAX_AGE_MINUTES = env_int("WAL_ARCHIVE_MAX_AGE_MINUTES", default=120)
# Диск сервера занят больше стольких процентов — беда.
DISK_ALERT_PERCENT = env_int("DISK_ALERT_PERCENT", default=80)

# --- Вход и сессия (ADR-081) ---
# Вход по логину или по почте (config/auth.py).
AUTHENTICATION_BACKENDS = ["config.auth.LoginOrEmailBackend"]
# Не заходил столько дней — входит заново; заходит регулярно — не выкидывает
# (config/session_refresh.py).
SESSION_COOKIE_AGE = env_int("SESSION_DAYS", default=14) * 24 * 60 * 60
# Столько неверных паролей подряд — вход для логина с этого адреса закрыт на
# столько минут после последней неудачи (config/login_limit.py).
LOGIN_FAIL_LIMIT = env_int("LOGIN_FAIL_LIMIT", default=10)
LOGIN_FAIL_MINUTES = env_int("LOGIN_FAIL_MINUTES", default=15)
# После пароля — код из Google Authenticator или запасной код (config/otp.py).
# В локальной версии выключено, в проде включено (config/settings/prod.py).
LOGIN_OTP_REQUIRED = env_bool("LOGIN_OTP_REQUIRED", default=False)
# Запасных кодов при привязке телефона; каждый действует один раз.
LOGIN_OTP_BACKUP_CODES = 10
# Так система подписана в приложении на телефоне.
OTP_TOTP_ISSUER = "SEO-система"
# Перед приложением — прокси, который ставит X-Forwarded-For (Caddy в проде).
# Локально прокси нет, и заголовку из запроса верить нельзя.
BEHIND_PROXY = False

# --- Адрес системы (ADR-081) ---
# Секретный путь на сервере: вся система — под /<путь>/ (админка — в его корне,
# справка — /<путь>/docs/, статика — /<путь>/static/), любой другой адрес Caddy
# обрывает без ответа (deploy/Caddyfile). Локально пусто: /admin/, /docs/, /static/.
SITE_PATH = env_str("SITE_PATH", default="").strip("/")
URL_ROOT = f"{SITE_PATH}/" if SITE_PATH else ""

STATIC_URL = f"{URL_ROOT}static/"
# Статика уровня проекта: расцветки админки (ADR-038).
STATICFILES_DIRS = [BASE_DIR / "config" / "static"]

# Загруженные файлы продавцов и каталога (E1-08, ADR-044). Не в static и не
# в media: внутри цены и контакты, по адресу их не раздаём. Воркер видит ту же
# папку — локально это каталог проекта, в проде — общий том (E10-01).
UPLOADS_DIR = BASE_DIR / "uploads"

# Собранная пользовательская документация — раздел «Документация» по адресу
# /docs/ (E9-07, ADR-056). Собирается при сборке образа (Dockerfile, стадия
# docs), поэтому не в каталоге проекта: /app локально — папка с хоста. После
# правки user-docs/ раздел обновит `make up`; писать и смотреть страницы на
# ходу — `make docs-serve`.
USER_DOCS_ROOT = Path("/opt/user-docs")

# --- Тестовый стенд (ADR-085) ---
# На стенде — True (config/settings/stand.py): плашка в шапке, запрет фоновых
# задач, кроме разрешённых, команда `manage.py stand`.
STAND = False
# Какие задачи очереди можно ставить, по имени; None — все. На стенде — только
# загрузка файлов: остальные ходят во внешние API или работают по расписанию
# (config/stand.py).
QUEUE_ALLOWED_TASKS: frozenset[str] | None = None

# В schema.sql первичные ключи — bigserial.
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Очереди: Celery + Redis (E2-01, ADR-039) ---
# Celery читает отсюда всё, что начинается с CELERY_ (config/celery.py).
CELERY_BROKER_URL = env_str("REDIS_URL")
# Задача выполняется сразу, в том же процессе, без воркера и Redis. В тестах
# включено всегда (tests/conftest.py); локально — отлаживать без воркера.
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", default=False)
# Ошибку задачи в этом режиме не поднимать там, где задачу поставили: иначе
# Celery выбрасывает наружу и сигнал повтора, и повторы не работают. Итог
# задачи — в журнале запусков, её ошибку поднимет `.get()` у результата.
CELERY_TASK_EAGER_PROPAGATES = False
CELERY_TASK_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = TIME_ZONE
# Результаты задач Celery не хранит: итог задачи — строки в базе (task_runs, checks).
CELERY_TASK_IGNORE_RESULT = True
# Сообщение удаляется из Redis только после завершения задачи: воркер
# остановили посреди задачи — она осталась в очереди и выполнится снова.
CELERY_TASK_ACKS_LATE = True
# Процесс воркера убит посреди задачи (нехватка памяти, жёсткий лимит) —
# задачу в очередь не возвращаем: иначе та, что роняет процесс, шла бы по кругу.
CELERY_TASK_REJECT_ON_WORKER_LOST = False
# Воркер берёт задачи по одной: остальные ждут в Redis, а не в его памяти.
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
# Не подтверждённое за это время сообщение Redis отдаёт снова — так
# возвращаются задачи жёстко убитого воркера. Больше самой долгой задачи и
# самой длинной паузы перед повтором (config/queue.py), иначе задача
# выполнится дважды.
CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": 60 * 60}
# Пропала связь с Redis — задачи с поздним подтверждением отменяются: Redis
# всё равно отдаст их снова (в Celery 6 так будет по умолчанию).
CELERY_WORKER_CANCEL_LONG_RUNNING_TASKS_ON_CONNECTION_LOSS = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# Зависшая задача (запрос без таймаута) иначе навсегда займёт процесс воркера.
# Мягкий лимит — исключение внутри задачи: повтор и алерт, как у любой ошибки;
# жёсткий убивает процесс, если задача не остановилась сама. Задача может
# задать свои лимиты (soft_time_limit, time_limit).
CELERY_TASK_SOFT_TIME_LIMIT = 10 * 60
CELERY_TASK_TIME_LIMIT = 12 * 60
# Логи — через LOGGING ниже (config/celery.py), print из задач — в stdout как есть.
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_WORKER_REDIRECT_STDOUTS = False
# Расписание beat — docs/13-CONFIG.md §3; время — в TIME_ZONE.
CELERY_BEAT_SCHEDULE = {
    # Пульс очереди: строка в «Запусках задач» раз в час. Нет строк — не
    # работает воркер или beat.
    "heartbeat": {
        "task": "heartbeat",
        "schedule": crontab(minute=0),
        # Пропущенный пульс (воркер лежал) не копится: выбрасывается до следующего.
        "options": {"expires": 50 * 60},
    },
    # Проверка индексации (E2-03): кому пора — решают сроки в настройке
    # INDEXATION_SCHEDULE; там же она выключается. Сводка оповещений — после
    # проверок, когда их результаты уже в журнале.
    "indexation": {
        "task": "indexation_schedule_run",
        "schedule": crontab(hour=6, minute=0),
        "options": {"expires": 12 * 60 * 60},
    },
    "indexation_alerts": {
        "task": "indexation_alerts",
        "schedule": crontab(hour=6, minute=30),
        "options": {"expires": 12 * 60 * 60},
    },
    # Здоровье прода (ADR-081): архив базы, бэкапы, проверки восстановления,
    # диск. В локальной версии проверять нечего — BACKUP_MONITOR выключен.
    "system_health": {
        "task": "system_health",
        "schedule": crontab(minute=15),
        "options": {"expires": 50 * 60},
    },
    # Курсы ЕЦБ (E1-07, ADR-043): ЕЦБ публикует их в рабочие дни около 16:00 по
    # CET, в 18:00 по Москве они уже есть. Пропущенный день догоняет следующий запуск.
    "exchange_rates": {
        "task": "exchange_rates_update",
        "schedule": crontab(hour=18, minute=0),
        "options": {"expires": 12 * 60 * 60},
    },
}

# --- Кеш: Redis, следующая база после очереди (E2-02) ---
# Отдельная база: cache.clear() очищает базу Redis целиком и в общей с
# очередью стёр бы задачи. Тесты подменяют кеш памятью процесса (conftest).
_broker = urlsplit(CELERY_BROKER_URL)
_cache_db = int(_broker.path.strip("/") or 0) + 1
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": urlunsplit(_broker._replace(path=f"/{_cache_db}")),
        "KEY_PREFIX": "seo",
    }
}

# --- Выдача Google: SERP API (E2-02, ADR-040) ---
# Ключ провайдера (SERPER_API_KEY) читает клиент при запросе: без ключа
# не работает поиск, а приложение стартует.
SERP_PROVIDER = env_str("SERP_PROVIDER", default="serper")
# Сколько стоят 1000 кредитов купленного пакета Serper, в центах: $1 → 100.
SERPER_CENTS_PER_1000 = env_int("SERPER_CENTS_PER_1000", default=100)
# Потрачено за сутки больше — поиск встаёт до полуночи (TIME_ZONE).
SERP_DAILY_BUDGET_CENTS = env_int("SERP_DAILY_BUDGET_CENTS", default=500)
# Сколько часов одинаковый запрос берётся из кеша, а не у провайдера.
SERP_CACHE_HOURS = env_int("SERP_CACHE_HOURS", default=24)

# Технические логи — в stdout, с run_id и маскировкой секретов (ADR-011).
# В проде JSON для grep и jq; local.py переключает на читаемый формат.
LOGGING = logging_config("json")

# Ошибки — в Sentry (ADR-013); пустой SENTRY_DSN — выключен.
init_sentry(env_str("SENTRY_DSN", default=""), environment=env_str("DJANGO_ENV"))

# «Удалить отмеченные» шлёт по полю на строку: на экране с «Показать все» их
# бывают тысячи, и штатный предел в 1000 ронял удаление (05.10.2026,
# TooManyFieldsSent на 7215 предложениях продавцов). Предел — защита от
# раздутых форм; у внутреннего инструмента на двоих 50 000 безопасно.
DATA_UPLOAD_MAX_NUMBER_FIELDS = 50_000

# Admin Interface открывает окно «добавить связанный объект» во фрейме той же
# страницы (ADR-038): фреймы разрешаем только своему сайту. W019 — проверка
# `check --deploy`, которая требует DENY.
X_FRAME_OPTIONS = "SAMEORIGIN"
SILENCED_SYSTEM_CHECKS = ["security.W019"]
