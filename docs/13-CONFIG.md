# 13. Конфигурация

Три уровня настроек, и путать их нельзя:

| Уровень | Где живёт | Меняется | Пример |
|---|---|---|---|
| Секреты и подключения | переменные окружения | при деплое | ключи API, пароль БД |
| Поведение системы | `settings.py` + env | при деплое | модель для задачи, размер батча |
| Правила проверки статьи | таблица `rules` | на лету, без деплоя | 1000 символов до первой ссылки |
| Пороги аудита и списки | таблица `domain_settings` | на лету, без деплоя | зелёная зона DR, белый список доменов |

Правило: **всё, что SEO-специалист может захотеть поменять без
программиста, живёт в базе, а не в коде.**

Правила и настройки в базе бывают общими и локальными (ADR-030):
`product_id` пусто — значение для всех продуктов, заполнен — для одного
продукта. Локальное перекрывает общее с тем же ключом или кодом.

---

## 1. Переменные окружения (`.env.example`)

```bash
# --- Общее ---
DJANGO_ENV=local                 # local | prod
DJANGO_SECRET_KEY=
DJANGO_DEBUG=true
ALLOWED_HOSTS=localhost,127.0.0.1
TIME_ZONE=Europe/Moscow

# --- База ---
POSTGRES_HOST=postgres
POSTGRES_PORT=5432
POSTGRES_DB=seo
POSTGRES_USER=seo
POSTGRES_PASSWORD=

# --- Вход и сессия --- ADR-081
SESSION_DAYS=14                  # не заходил столько дней — входит заново
LOGIN_FAIL_LIMIT=10              # столько неверных паролей подряд — вход закрыт
LOGIN_FAIL_MINUTES=15            # на столько минут после последней неудачи
LOGIN_OTP_REQUIRED=false         # true — после пароля код из Google Authenticator; в проде включён и без строки

# --- Прод: адрес и веб-сервер --- compose.prod.yaml, ADR-081; локально не нужны
SITE_ADDRESS=                    # домен системы для Caddy: seo.example.com
SITE_PATH=                       # секретный путь: система — <адрес>/<путь>/, на сервере обязателен; пусто — /admin/
TLS_MODE=auto                    # сертификат Caddy: auto — домен; ip — Let's Encrypt на IP; ip-staging — проба
SECURE_HSTS_SECONDS=0            # «только HTTPS» в браузере; после проверки HTTPS — 31536000
WEB_WORKERS=3                    # процессов gunicorn

# --- Бэкапы --- E10-03, ADR-081; только прод (compose.prod.yaml, контейнер backup)
BACKUP_MONITOR=false             # true — раз в час проверять архив, бэкапы и диск
PG_ARCHIVE_MODE=off              # on — изменения базы в течение минуты уходят в архив B2
B2_ENDPOINT=                     # https://s3.<регион>.backblazeb2.com
B2_REGION=                       # регион из адреса: eu-central-003
B2_BUCKET=
B2_KEY_ID=
B2_APPLICATION_KEY=
BACKUP_R2_ENABLED=false          # true — ночная копия ещё и в Cloudflare R2 (вторая компания)
BACKUP_KEEP_DAYS=                # хранилище на самом сервере: чистить копии старше N дней (у B2 — правило корзины)
COMPOSE_PROFILES=                # local-backup — служба storage, хранилище копий на сервере (docs/18-SERVER-SETUP.md §11)
R2_ENDPOINT=                     # https://<номер аккаунта>.r2.cloudflarestorage.com
R2_BUCKET=
R2_ACCESS_KEY_ID=
R2_SECRET_ACCESS_KEY=
BACKUP_WALG_KEY=                 # 64 знака hex; без него архив не прочитать — копия в менеджере паролей
BACKUP_FILES_PASSWORD=           # шифрует дампы и файлы; без него их не прочитать — копия там же
BACKUP_MAX_AGE_HOURS=26          # снимок, дамп и файлы старше — оповещение
RESTORE_TEST_MAX_AGE_DAYS=8      # проверка восстановления старше — оповещение
WAL_ARCHIVE_MAX_AGE_MINUTES=120  # изменения не уходили в архив дольше — оповещение
DISK_ALERT_PERCENT=80            # диск занят больше — оповещение

# --- Очереди ---
REDIS_URL=redis://redis:6379/0
CELERY_TASK_ALWAYS_EAGER=false   # true — задачи сразу, без воркера; тесты включают сами

# --- LLM ---
ANTHROPIC_API_KEY=
LLM_MODEL_CHEAP=
LLM_MODEL_STRONG=
LLM_MAX_COST_PER_CHAIN_CENTS=200 # предохранитель на одну цепочку
LLM_TIMEOUT_SECONDS=120
LLM_MAX_RETRIES=3

# --- Эмбеддинги (E6-06, E5-03) --- у Anthropic своей модели нет, ADR-022
EMBEDDINGS_PROVIDER=voyage
VOYAGE_API_KEY=
EMBEDDINGS_MODEL=voyage-4-lite

# --- SERP --- выдача Google, ADR-040
SERP_PROVIDER=serper             # serper
SERPER_API_KEY=
SERPER_CENTS_PER_1000=100        # цена 1000 кредитов купленного пакета, центы
SERP_DAILY_BUDGET_CENTS=500      # больше за сутки — поиск встаёт до полуночи
SERP_CACHE_HOURS=24              # одинаковый запрос столько часов — из кеша

# --- Ahrefs ---
AHREFS_API_KEY=
AHREFS_ENABLED=false             # см. Q2, пока не подтверждён доступ
AHREFS_DAILY_UNITS_LIMIT=50000

# --- Collaborator --- сделки по кнопке, только чтение, ADR-079
COLLABORATOR_API_KEY=            # профиль на collaborator.pro → «API» → токен

# --- Краулер ---
CRAWLER_USER_AGENT=
CRAWLER_TIMEOUT_SECONDS=30
CRAWLER_MAX_REDIRECTS=5
CRAWLER_RATE_LIMIT_PER_DOMAIN=1  # запросов в секунду

# --- Уведомления ---
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
SENTRY_DSN=                      # до прода GlitchTip, в проде sentry.io — ADR-026

# --- Продукты ---
PRIMARY_PRODUCT_DOMAIN=convertio.co
```

**Правила:**
- в репозитории только `.env.example` с пустыми значениями;
- `SESSION_DAYS`, `LOGIN_FAIL_LIMIT`, `LOGIN_FAIL_MINUTES` — вход (ADR-081):
  сессия кончается через столько дней без захода; столько неверных паролей
  подряд — вход для логина с этого адреса закрыт на столько минут после
  последней неудачи;
- `SITE_ADDRESS`, `SITE_PATH`, `SECURE_HSTS_SECONDS`, `WEB_WORKERS` — только прод
  (`compose.prod.yaml`): домен для Caddy, срок «только HTTPS» в браузере
  (0, пока HTTPS на сервере не проверен; запомненное браузером не отменить),
  число процессов gunicorn. На тестовой копии прода ещё `ENV_FILE`,
  `HTTPS_BIND`, `HTTP_BIND`, `APP_VERSION` — подстановки compose, не настройки
  приложения;
- `AHREFS_ENABLED=false` по умолчанию — чтобы случайно не сжечь юниты
  на этапе разработки;
- `COLLABORATOR_API_KEY` — личный токен пользователя Collaborator: все методы
  API только читают, система берёт им сделки по кнопке «Обновить из
  Collaborator» (ADR-079). Ключ читает задача очереди и кнопка — после правки
  `.env` пересоздать приложение и очередь (`make up`, `make restart-queue`).
  Отозвать — «Regenerate token» в профиле;
- любой ключ, попавший в git, считается скомпрометированным и ротируется,
  даже если коммит отменён.

**Тестовый стенд** (ADR-085) — свой файл `.env.stand`, его заводит пульт
(`deploy/seo stand`), в `.env.example` его ключей нет: `DJANGO_ENV=stand`, свои
`DJANGO_SECRET_KEY` и `POSTGRES_*`, `SITE_ADDRESS`, `SITE_PATH`, `TLS_MODE`,
`TIME_ZONE` — как у прода, `LOGIN_OTP_REQUIRED=false`, `STAND_ADMIN_PASSWORD` —
пароль `stand-admin`. `STAND_PLAIN_HTTP=true` ставит `deploy/stand/local.yaml`:
локальный стенд — без HTTPS. `STAND_BIND` — порт стенда у Caddy (по умолчанию
8443), подстановка compose. Ключей Serper, Collaborator, B2 и `SENTRY_DSN` у
стенда нет. Какие задачи очереди можно ставить, — `QUEUE_ALLOWED_TASKS` в
настройках стенда (`config/settings/stand.py`), не переменная окружения.

---

## 2. Правила и пороги

Ниже — стартовые значения. Общие заполняет миграция данных в E5-02.
Локальные вводит человек на странице продукта в админке (E1-05):
заводя продукт, он видит, какие настройки нужно заполнить, и правит их
там же.

**Общее и локальное.** Общее — то, что описывает качество площадки и
текста вообще и от ниши не зависит. Локальное — то, что зависит от ниши
и бюджета продукта: тематики, разделы сайта, ценовой ориентир,
авторитетные источники. Колонка «Уровень» ниже; «Convertio» — локальное
значение этого продукта. У нового продукта локальных значений нет, пока
их не завели: тогда действует общее, а где общего нет — признак не
считается (например, `expected_spend` пусто без `PRICE_REFERENCE`).
Переопределить для продукта можно любую настройку, не только
отмеченные «Convertio» (ADR-035): на странице продукта — таблица
«Другие настройки продукта». Список ключей — `SETTING_KEYS` в
`apps/content/domain_settings.py`.

### 2.1. Проверка статьи — таблица `rules`

Все стартовые правила — общие (`product_id` пусто). Локальное правило
продукта — строка с тем же `code` и его `product_id`: другие `params`
или `is_active = false`, если правило продукту не нужно.

`critical_if_beyond_share`: ссылка дальше этой доли текста — результат
проверки записывается с `severity = critical`, хотя базовая критичность
правила — `medium` (`04-DOMAIN-RULES.md` §3.2).

`check_type`: `deterministic` — код, `llm` — критик, `human` — вычитка.
Критичность сверена с чек-листом промпта аудитора; где промпт
противоречит сам себе, решение и причина записаны в
`04-DOMAIN-RULES.md` §3.

| code | severity | check_type | params |
|---|---|---|---|
| `LINK_NOFOLLOW` | critical | deterministic | `{}` |
| `LINK_REL_SPAM` | critical | deterministic | `{"forbidden": ["sponsored","ugc"]}` |
| `AD_LABEL` | critical | deterministic | `{"markers": ["sponsored","advertisement","partner content","promoted"]}` |
| `WRONG_TARGET` | critical | deterministic | `{}` |
| `ANCHOR_MISMATCH` | critical | deterministic | `{"case_sensitive": false}` |
| `NOINDEX` | critical | deterministic | `{}` |
| `BAD_INTEGRATION` | critical | llm | `{}` |
| `LINK_POSITION_FIRST` | medium | deterministic | `{"max_chars": 1000, "tolerance": 200, "critical_if_beyond_share": 0.33}` |
| `LINK_POSITION_SECOND` | medium | deterministic | `{"max_chars": 2000, "tolerance": 200, "critical_if_beyond_share": 0.33}` |
| `PRODUCT_LINKS_COUNT` | medium | deterministic | `{"min": 1, "max": 2}` |
| `OFF_TOPIC` | medium | llm | `{}` |
| `NO_AUTHORITY_LINKS` | medium | deterministic | `{"min": 1, "whitelist_key": "AUTHORITY_DOMAINS"}` |
| `NO_HOMEPAGE_ANNOUNCE` | medium | deterministic | `{}` |
| `DEPTH_OVER_2_CLICKS` | medium | deterministic | `{"max_clicks": 2}` |
| `RAW_AI_TEXT` | medium | llm | `{}` |
| `LINK_NOT_VISIBLE` | medium | human | `{}` |
| `TOO_MANY_INTERNAL` | soft | deterministic | `{"max": 2}` |
| `NO_TOC` | soft | deterministic | `{}` |
| `NO_TABLES` | soft | deterministic | `{}` |
| `WEAK_STRUCTURE` | soft | deterministic | `{"min_h2": 3, "min_lists": 1, "min_images": 1}` |
| `ARTICLE_LENGTH` | soft | deterministic | `{"min_words": 900, "max_words": 2500}` |
| `STYLE_ISSUES` | soft | llm | `{}` |

### 2.2. Аудит площадки — таблица `domain_settings`

| key | Уровень | value |
|---|---|---|
| `TRAFFIC_ZONES` | общее | `{"green": 10000, "yellow": 3000}` |
| `DR_ZONES` | общее | `{"green": 50, "yellow": 35}` |
| `KEYWORDS_ZONES` | общее | `{"green": 100, "yellow": 20}` |
| `GRAY_ZONES` | общее | `{"green": 10, "yellow": 25}`. Условия запроса серости — не настройка, а наборы по языкам в карточке площадки (`gray_term_sets`, ADR-074) |
| `PRICE_REFERENCE` | Convertio | `{"total_eur": 550, "writing_eur": 50, "announce_eur": 100}`. `writing_eur` — порог «пишем мы» в `v_product_site_latest` |
| `PROJECT_TOPICS` | Convertio | список тематик проекта из `04-DOMAIN-RULES.md` §1.0 — в написании Collaborator, «Мобильные технологи» без последней «и» |
| `SPECIAL_TOPICS` | общее | четыре категории «особых тематик»: «Азартные игры», «Кредитование, микрозаймы», «Форекс, брокеры», «Сайты знакомств» |

### 2.3. Контент — таблица `domain_settings`

| key | Уровень | value |
|---|---|---|
| `SIMILARITY_THRESHOLD` | общее | `{"max_cosine": 0.85}` — см. Q6, подобрать эмпирически |
| `FACT_ROTATION_WINDOW` | общее | `{"last_n_articles": 10}` |
| `REVISION_LIMIT` | общее | `{"max_iterations": 3}` |
| `ANCHOR_REUSE_WINDOW` | общее | `{"days": 90, "max_on_similar_sites": 3}` — см. Q4 |
| `AUTHORITY_DOMAINS` | Convertio | белый список авторитетных доменов, см. §4 |
| `TOOL_CATEGORIES` | Convertio | `["Main", "Video", "Audio", "Image", "Doc"]` — разделы сайта продукта, допустимые значения `keywords.tool` и `anchor_patterns.tool` |

---

### 2.4. Проверки — таблица `domain_settings`

| key | Уровень | value |
|---|---|---|
| `INDEXATION_SCHEDULE` | общее | `{"enabled": false, "first_check_days": 3, "retry_days": 1, "recheck_days": 30, "alert_after_days": 30}` — проверка индексации (E2-03, ADR-042): по расписанию или нет; первая проверка через N дней после публикации; повтор, пока статьи нет в индексе; перепроверка статьи в индексе; оповещение после N дней без индекса (0 — при первой неудаче). Заводит миграция `content.0003` выключенной; форма значения проверяется в админке |

### 2.5. Загрузка цен — таблица `domain_settings`

| key | Уровень | value |
|---|---|---|
| `OFFER_RECHECK` | общее | `{"min_change_pct": 3}` — предложение продавца, которое человек уже разобрал, при следующей загрузке снова ждёт решения, только если цена изменилась больше чем на столько процентов: цены Collaborator в евро плывут с курсом (E1-08, ADR-044). Заводит миграция `content.0004`; форма значения проверяется в админке |
| `UPLOAD_PRICE_CAP` | общее | `{"eur": 5000}` — цена из файла размещений выше этой суммы в евро (другие валюты — по курсу) похожа на ошибку — например, цену набрали без разделителя центов (цены вида «197.393» загрузка сама читает как 197,39). Не записывается, строка — в сводке до записи (E1-09, ADR-051). Заводит миграция `content.0005`; форма значения проверяется в админке |
| `ANCHOR_RECOMMEND` | общее, продукт может переопределить | `{"skip_top": 3, "limit": 10}` — рекомендации анкоров над ссылками размещения: ключ на позиции от 1 до `skip_top` не предлагается (04-DOMAIN-RULES §2.2), в списке `limit` анкоров (E3-05, ADR-059). Заводит миграция `content.0007`; форма значения проверяется в админке |

### 2.6. Экономика — таблица `domain_settings`

| key | Уровень | value |
|---|---|---|
| `MONTHLY_BUDGET` | общее, продукт может переопределить | `{"eur": 30000}` — бюджет на размещения в месяц, евро: экран «Работа → Экономика» сравнивает с ним потраченное и запланированное; каждый месяц начинается с полной суммы, у «Всех продуктов» — сумма бюджетов продуктов (ADR-071). Заводит миграция `content.0008`; форма значения проверяется в админке |

### 2.7. Совместная работа — таблица `domain_settings`

| key | Уровень | value |
|---|---|---|
| `EDIT_LOCK` | общее | `{"idle_minutes": 15}` — блокировка правки карточки площадки и размещений (ADR-077) снимается сама через столько минут без правок, если панель не закрыли. Заводит миграция `content.0010`; форма значения проверяется в админке |

### 2.8. Сверка с Collaborator — таблица `domain_settings`

| key | Уровень | value |
|---|---|---|
| `COLLABORATOR_PROJECTS` | продукт | `[144728]` — номера проектов Collaborator, сделки которых сверяются с размещениями продукта (ADR-080). Поле «Проекты Collaborator» на странице продукта; пусто — проект с тем же названием, что у продукта. Миграцией не заводится |

### 2.9. Экраны — таблица `domain_settings`

| key | Уровень | value |
|---|---|---|
| `SITE_LIST_FILTER` | общее | `{"recent": 10}` — сколько последних рабочих списков в выпадающем фильтре «Список» на экране «Площадки». Выбранный старый список остаётся в выпадающем, остальные — пунктом «Старые списки…» («Справочники → Рабочие списки»). Нет значения — все списки. Заводит миграция `content.0011`; форма значения проверяется в админке (ADR-033, уточнение 09.11.2026) |

---

## 3. Расписание задач (Celery beat)

| Задача | Расписание |
|---|---|
| Пульс очереди — строка в «Запусках задач», что воркер и beat живы (E2-01) | каждый час, в :00 |
| Проверка индексации — кому пора по `INDEXATION_SCHEDULE`; выключено в настройке — никого (E2-03) | ежедневно 06:00 |
| Сводка «статьи не в индексе дольше срока» — одно событие GlitchTip (E2-03) | ежедневно 06:30 |
| Здоровье прода — архив изменений базы, свежие бэкапы, проверки восстановления, диск; беда — событие GlitchTip (ADR-081). Включает `BACKUP_MONITOR` | каждый час, в :15 |
| Полный снимок базы в B2 — контейнер `backup` прода, не очередь (ADR-081) | ежедневно 03:00 |
| Ночной дамп базы и файлы загрузок в B2 и, если `BACKUP_R2_ENABLED`, в R2 — контейнер `backup` | ежедневно 03:30 |
| Проверка восстановления: архив B2 на минуту перед проверкой и ночные дампы B2 и R2 (если включён) во временные базы — контейнер `backup` | воскресенье 04:30 |
| Курсы ЕЦБ к евро — для сравнения цен продавцов в разных валютах; пропущенный день догоняется (E1-07, ADR-043) | ежедневно 18:00 |
| Проверка живости ссылок | ежедневно 07:00, порциями |
| Утренняя сводка в Telegram | ежедневно 09:00 |
| Обновление позиций ключей | понедельник 05:00 |
| Обновление метрик площадок | 1-е число месяца |
| Gray scan активных площадок | не по расписанию: замер вручную в карточке площадки (ADR-054) |
| Напоминание обновить цены вручную | 1-е число квартала, пока нет API Collaborator |
| Контроль свежести фактов | 1-е число месяца |
| Проверка дневных лимитов API | каждый час |

Время указано в `TIME_ZONE`.

---

## 4. Белый список авторитетных доменов

Нужен для правила `NO_AUTHORITY_LINKS`. Хранится в `domain_settings`
под ключом `AUTHORITY_DOMAINS`, локально для продукта: уместные
источники зависят от ниши. Локальный список полный — общий к нему не
добавляется. Стартовый набор задаёт человек — я не угадываю, какие
источники вы считаете уместными.

Ориентир по типам: справочные ресурсы (Wikipedia), крупные
технологические медиа, спецификации и документация форматов (W3C, IETF,
разработчики кодеков), статистические и исследовательские сайты.

Задача на заполнение — E5-02.

---

## 5. Что настраивается только кодом

Чтобы не было соблазна вынести в базу лишнее:

- структура промптов (живёт в `prompt_variants`, но формат — код);
- схемы JSON-ответов;
- логика теста на извлечение;
- порядок шагов пайплайна генерации;
- модель данных;
- повторы фоновых задач, лимит времени задачи, расписание beat —
  `config/queue.py`, `config/settings/base.py` (ADR-039).
- папка загруженных файлов продавцов и каталога — `UPLOADS_DIR =
  BASE_DIR / "uploads"` (`config/settings/base.py`, E1-08): в git не
  идёт, по адресу не раздаётся; воркер видит её локально через каталог
  проекта, в проде — общим томом (E10-01). У задач загрузки
  (`upload_check`, `upload_write`) свои лимиты времени — 30 и 35 минут
  (`apps/sites/tasks.py`): каталог Collaborator — 45 000 строк. Строки
  каталога для фильтров «Добавить новые» живут в кеше 7 дней, облачков
  у поля — до 8 (`apps/sites/uploads/filters.py`);
- папка собранной пользовательской документации — `USER_DOCS_ROOT =
  Path("/opt/user-docs")` (`config/settings/base.py`, E9-07, ADR-056): сайт
  собирается стадией `docs` образа, раздел «Документация» отдаёт его по
  `/docs/` вошедшим. Не в каталоге проекта: локально `/app` — папка с хоста;
- JIT Postgres для соединений приложения выключен
  (`DATABASES["default"]["OPTIONS"]`): у запросов админки компиляция
  дольше самого запроса — «Площадки» на 40 000 площадок 3,5 с с JIT и
  1,6 с без него (E1-07).
