"""Тестовый стенд: всё как в проде, кроме того, что прод задеть не должно (ADR-085).

Стенд — тот же образ и `compose.prod.yaml` под своим именем проекта
(`deploy/stand/`). На сервере он живёт на том же адресе, что прод, только на
порту 8443, — а cookie у браузера общие для всех портов одного адреса. Поэтому
у стенда свои имена cookie, и живут они только под его путём: вход на стенд не
выбивает из прода, и наоборот.

Внешних ключей (Serper, Collaborator, GlitchTip) у стенда нет; из фоновых задач
работают только загрузки файлов — остальные отвечают окном «Это тестовый стенд»
(config/stand.py). Расписания (beat) нет.
"""

from config.env import env_bool
from config.settings.prod import *  # noqa: F403
from config.settings.prod import URL_ROOT

STAND = True
QUEUE_ALLOWED_TASKS = frozenset({"upload_check", "upload_write"})

# Свои имена и путь: cookie прода (seo_session, csrftoken, путь «/») стенд не
# трогает, а свои прод не видит — путь стенда к адресам прода не подходит.
SESSION_COOKIE_NAME = "seo_stand_session"
CSRF_COOKIE_NAME = "seo_stand_csrftoken"
SESSION_COOKIE_PATH = f"/{URL_ROOT}"
CSRF_COOKIE_PATH = f"/{URL_ROOT}"
# Сообщения после действий — в сессии, а не в cookie «messages»: та кладётся на
# весь адрес и попала бы в прод.
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
# Стенд в локальной версии — по http://localhost:8443 (deploy/stand/local.yaml): без
# HTTPS cookie с пометкой «только HTTPS» браузер не вернёт. На сервере — HTTPS.
if env_bool("STAND_PLAIN_HTTP", default=False):
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_SECURE = False

# Вход — только пароль (пользователь, 30.11.2026): стенд почти всё время
# выключен, путь секретный, попытки входа ограничены.
LOGIN_OTP_REQUIRED = env_bool("LOGIN_OTP_REQUIRED", default=False)
