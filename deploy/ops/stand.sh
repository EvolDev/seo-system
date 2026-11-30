# Пульт: тестовый стенд (ADR-085; docs/17-OPERATIONS.md §7).
# shellcheck disable=SC2016  # $POSTGRES_USER и т. п. раскрывает оболочка контейнера
#
# Стенд — копия системы, чтобы проверять новое и показывать коллегам, никому не
# мешая: compose.prod.yaml + deploy/stand/, проект seo-stand, тот же образ, что
# потом уйдёт на прод. На сервере — https://<адрес>:8443/<путь стенда>/ через
# Caddy прода; в локальной версии — https://localhost:8443/<путь>/ со своим Caddy.
#
# Что где (всё — не в git):
#   .env.stand      — настройки стенда: путь, пароль stand-admin, ключи; заводит
#                     пульт при первом обновлении;
#   .stand/src      — исходники версии стенда (git worktree), из них сборка;
#   .stand/work     — снимок базы и учётки на время заливки данных;
#   .stand/version  — какая версия и ветка на стенде.
# Прод при заливке только читается: pg_dump и копия файлов загрузок.

STAND_DIR="$ROOT/.stand"
STAND_SRC="$STAND_DIR/src"
STAND_WORK="$STAND_DIR/work"
STAND_STATE="$STAND_DIR/version"
STAND_ADMIN=stand-admin

# --- Мелочи ------------------------------------------------------------------

random_hex() {
    od -An -tx1 -N"$1" /dev/urandom | tr -d ' \n'
}

stand_value() {
    env_value "$STAND_ENV" "$1"
}

stand_state() {
    sed -n "s/^$1=//p" "$STAND_STATE" 2>/dev/null | tail -n 1 || true
}

stand_version() {
    stand_state version
}

stand_home() {
    echo "$(site_url)/$(site_path)/"
}

stand_running() {
    [ -n "$(dc ps -q --status running app 2>/dev/null)" ]
}

# Прод (на сервере) или рабочая база локальной версии — их стенд только читает.
source_dc() {
    if on_server; then
        docker compose -p seo -f "$ROOT/compose.prod.yaml" "$@"
    else
        docker compose -p seo-system -f "$ROOT/compose.yaml" "$@"
    fi
}

# Без сети seo_gate (её заводит прод с ADR-085) стенду на сервере не войти.
stand_gate_ready() {
    if on_server && ! docker network inspect seo_gate >/dev/null 2>&1; then
        fail "нет входа к стенду (сеть seo_gate): сначала обновите прод до версии со стендом"
        return 1
    fi
}

# Настройки стенда — один раз: случайные ключ и пароли. Адрес, путь, сертификат и
# часовой пояс — как у прода (из его .env): адрес стенда — адрес прода с :8443
# (пользователь, 01.12.2026). В локальной версии — localhost и путь локальной версии.
stand_init_env() {
    [ -f "$STAND_ENV" ] && return 0
    local address=localhost tls="" tz="" path
    if on_server; then
        address=$(env_value "$ROOT/.env" SITE_ADDRESS)
        tls=$(env_value "$ROOT/.env" TLS_MODE)
        tz=$(env_value "$ROOT/.env" TIME_ZONE)
        [ -n "$address" ] || {
            fail "в .env прода нет SITE_ADDRESS — не знаю адреса сервера"
            return 1
        }
    fi
    path=$(env_value "$ROOT/.env" SITE_PATH)
    path=${path#/}
    path=${path%/}
    say "Настройки стенда → $STAND_ENV"
    (
        umask 077
        cat >"$STAND_ENV" <<EOF
# Тестовый стенд (ADR-085): завёл пульт $(date '+%Y-%m-%d %H:%M'). Не в git.
DJANGO_ENV=stand
DJANGO_SECRET_KEY=$(random_hex 32)
ALLOWED_HOSTS=$address,localhost,127.0.0.1
POSTGRES_HOST=postgres
POSTGRES_DB=seo_stand
POSTGRES_USER=seo_stand
POSTGRES_PASSWORD=$(random_hex 16)
REDIS_URL=redis://redis:6379/0
SITE_ADDRESS=$address
SITE_PATH=${path:-admin}
TLS_MODE=${tls:-auto}
TIME_ZONE=${tz:-Europe/Moscow}
LOGIN_OTP_REQUIRED=false
STAND_ADMIN_PASSWORD=$(random_hex 8)
EOF
    )
    done_msg "адрес стенда: $(stand_home)"
}

stand_state_write() {
    mkdir -p "$STAND_DIR"
    printf 'version=%s\nbranch=%s\nupdated=%s\n' "$1" "$2" "$(date '+%Y-%m-%d %H:%M')" >"$STAND_STATE"
}

# Откуда данные — отметка в папке загрузок стенда (её пишет manage.py stand prepare).
stand_data_text() {
    dc exec -T app python manage.py shell -c 'from config.stand import data_text; print(data_text())' 2>/dev/null \
        || echo "неизвестно (стенд выключен)"
}

stand_where() {
    printf '\nАдрес:   %s\nЛогин:   %s\nПароль:  %s\n' \
        "$(stand_home)" "$STAND_ADMIN" "$(stand_value STAND_ADMIN_PASSWORD)"
}

# --- Обновить: поставить ветку ------------------------------------------------

# Коммит ветки. На сервере — только с GitHub: своя main сервера — версия прода.
# В локальной версии — своя ветка, если есть (можно не пушить), иначе с GitHub.
stand_resolve() {
    local branch=$1 sha=""
    if ! on_server; then
        sha=$(git -C "$ROOT" rev-parse --verify --quiet "$branch^{commit}" || true)
    fi
    if [ -z "$sha" ]; then
        git -C "$ROOT" fetch --quiet origin "$branch" 2>/dev/null || return 1
        sha=$(git -C "$ROOT" rev-parse FETCH_HEAD)
    fi
    echo "$sha"
}

# Образ версии: тот же тег, что соберёт и выкладка прода, — потом прод его и
# возьмёт, не пересобирая. Исходники — отдельная папка: код прода не трогаем.
stand_build() {
    local sha=$1 version
    version=$(short_sha "$sha")
    if docker image inspect "$APP_IMAGE:$version" >/dev/null 2>&1; then
        done_msg "образ $version уже собран"
        return 0
    fi
    say "Сборка образа $version (2–4 минуты)"
    mkdir -p "$STAND_DIR"
    if [ -e "$STAND_SRC/.git" ]; then
        git -C "$STAND_SRC" checkout --quiet --detach --force "$sha"
    else
        git -C "$ROOT" worktree prune
        git -C "$ROOT" worktree add --quiet --detach "$STAND_SRC" "$sha"
    fi
    # Сборка — compose-файлом самой версии, как у выкладки прода: тот же образ.
    ENV_FILE="$STAND_ENV" APP_VERSION="$version" docker compose -p seo-stand \
        -f "$STAND_SRC/compose.prod.yaml" --env-file "$STAND_ENV" build app
}

stand_update() {
    local branch=$1 sha version prev started
    started=$(date +%s)
    stand_gate_ready || return 1
    stand_init_env || return 1
    sha=$(stand_resolve "$branch") || {
        fail "ветку «$branch» не нашла ни здесь, ни на GitHub"
        return 1
    }
    version=$(short_sha "$sha")
    prev=$(stand_version)
    say "Стенд: $branch → $version — $(git -C "$ROOT" log -1 --format=%s "$sha")"
    stand_build "$sha" || {
        fail "сборка не удалась — на стенде прежняя версия"
        return 1
    }

    say "Миграции базы стенда"
    ver "$version" dc up -d --no-build postgres redis
    ver "$version" dc run --rm -T app python manage.py migrate --noinput || {
        fail "миграции не применились — на стенде прежняя версия"
        return 1
    }
    ver "$version" dc run --rm -T app python manage.py stand admin

    say "Перезапуск стенда"
    ver "$version" dc up -d --no-build --remove-orphans

    say "Проверка: стенд открывается"
    if wait_healthy; then
        stand_state_write "$version" "$branch"
        history_add stand "${prev:--}" "$version"
        done_msg "на стенде $version ($branch) · $(($(date +%s) - started)) с"
        stand_where
        return 0
    fi
    if [ -n "$prev" ] && [ "$prev" != "$version" ]; then
        warn "стенд не открылся — возвращаю прежнюю версию $prev"
        ver "$prev" dc up -d --no-build
        if wait_healthy; then
            fail "версия $version не поднялась, на стенде прежняя $prev — смотрите «Журналы стенда»"
            return 1
        fi
    fi
    fail "стенд не открывается — смотрите «Журналы стенда»"
}

op_stand_update() {
    local branch
    branch=$(ui_input "Какую ветку поставить на стенд?$(on_server && echo ' (с GitHub)')" \
        "${SEO_STAND_BRANCH:-$(stand_state branch)}")
    branch=${branch:-main}
    run_logged stand-update stand_update "$branch"
}

# --- Данные: свежие с прода, ночная копия на дату, локальная база, снимок -------

# Ночные копии в хранилище бэкапов прода: «2026-11-28-0300» — новые первыми.
stand_days() {
    source_dc exec -T backup bash -c \
        "source $BACKUP_LIB/lib.sh && rclone_env && rclone lsf b2:db --files-only" 2>/dev/null \
        | sed -n 's/^seo-\(.*\)\.dump$/\1/p' | sort -r || true
}

day_text() {
    # 2026-11-28-0300 → 28.11 03:00
    local d=$1
    printf '%s.%s %s:%s' "${d:8:2}" "${d:5:2}" "${d:11:2}" "${d:13:2}"
}

# Снимок базы источника → $1. Печатает, как назвать данные на плашке стенда.
stand_fetch_db() {
    local from=$1 dump=$2 day path
    case "$from" in
        prod | local)
            source_dc exec -T postgres sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >"$dump"
            ;;
        date:*)
            day=${from#date:}
            source_dc exec -T backup bash -c \
                "source $BACKUP_LIB/lib.sh && rclone_env && rclone cat b2:db/seo-$day.dump" >"$dump"
            ;;
        file:*)
            path=${from#file:}
            cp "$path" "$dump"
            ;;
    esac
}

stand_source_text() {
    case "$1" in
        prod) echo "прод на $(date '+%d.%m %H:%M')" ;;
        local) echo "локальная база на $(date '+%d.%m %H:%M')" ;;
        date:*) echo "копия прода на $(day_text "${1#date:}")" ;;
        file:*) echo "снимок $(basename "${1#file:}")" ;;
    esac
}

# Файлы загрузок источника → том стенда. Копирует разовый контейнер стенда его
# пользователем: файлы сразу с нужным владельцем. Источник — только чтение.
stand_fetch_uploads() {
    local from=$1 version=$2 day
    local clean='find /app/uploads -mindepth 1 -delete'
    local count='echo "файлов: $(find /app/uploads -type f | wc -l)"'
    case "$from" in
        prod)
            ver "$version" dc run --rm --no-deps -T -v seo_uploads:/from:ro app \
                sh -c "$clean && cp -R /from/. /app/uploads/ && $count"
            ;;
        local)
            if [ ! -d "$ROOT/uploads" ]; then
                ver "$version" dc run --rm --no-deps -T app sh -c "$clean && $count"
                return
            fi
            ver "$version" dc run --rm --no-deps -T -v "$ROOT/uploads":/from:ro app \
                sh -c "$clean && cp -R /from/. /app/uploads/ && $count"
            ;;
        date:*)
            day=${from#date:}
            source_dc exec -T backup bash -c \
                "source $BACKUP_LIB/lib.sh && rclone_env && rclone cat b2:uploads/uploads-$day.tar" \
                | ver "$version" dc run --rm --no-deps -T app sh -c \
                    "$clean && tar -C /app/uploads --no-same-owner --no-same-permissions --no-overwrite-dir -xf - && $count"
            ;;
        file:*)
            echo "файлы загрузок — прежние: в снимке базы их нет"
            ;;
    esac
}

stand_data() {
    local from=$1 version dump accounts label started
    started=$(date +%s)
    version=$(stand_version)
    [ -n "$version" ] || {
        fail "на стенде ещё нет версии — сначала «Обновить»"
        return 1
    }
    stand_gate_ready || return 1
    mkdir -p "$STAND_WORK"
    dump="$STAND_WORK/data.dump"
    accounts="$STAND_WORK/accounts.json"
    rm -f "$dump" "$accounts"

    say "Учётки, заведённые на стенде, — откладываю"
    ver "$version" dc up -d --no-build postgres redis
    ver "$version" dc run --rm --no-deps -T app python manage.py stand export >"$accounts" 2>/dev/null \
        || echo "[]" >"$accounts"
    done_msg "учёток стенда: $(grep -o '"username"' "$accounts" | wc -l)"

    label=$(stand_source_text "$from")
    say "Снимок базы: $label"
    stand_fetch_db "$from" "$dump" || true
    [ -s "$dump" ] || {
        fail "снимок базы пустой — стенд не тронут"
        rm -f "$dump"
        return 1
    }
    done_msg "снимок: $(du -h "$dump" | cut -f1)"

    say "База стенда — заново"
    dc stop app worker >/dev/null 2>&1 || true
    dc exec -T postgres sh -c \
        'dropdb -U "$POSTGRES_USER" --if-exists --force "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
    dc exec -T postgres sh -c \
        'pg_restore --no-owner --no-acl --exit-on-error -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <"$dump" || {
        fail "снимок не развернулся — база стенда неполная; повторите заливку"
        return 1
    }
    rm -f "$dump"
    done_msg "база развёрнута"

    say "Файлы загрузок"
    stand_fetch_uploads "$from" "$version" || warn "файлы загрузок скопировались не все"

    say "Миграции версии стенда"
    ver "$version" dc run --rm --no-deps -T app python manage.py migrate --noinput || {
        fail "миграции не применились — версия стенда старше данных? Обновите стенд и залейте снова"
        return 1
    }

    say "Входы: прода — закрыты, учётки стенда — на месте"
    ver "$version" dc run --rm --no-deps -T app \
        python manage.py stand prepare --source "$label" --accounts - <"$accounts"
    rm -f "$accounts"

    say "Запуск стенда"
    ver "$version" dc up -d --no-build
    if wait_healthy; then
        done_msg "на стенде — $label · $(($(date +%s) - started)) с"
        stand_where
        return 0
    fi
    fail "стенд не открылся — смотрите «Журналы стенда»"
}

op_stand_data() {
    local choice from=""
    if on_server; then
        choice=$(ui_menu "Данные стенда" \
            "Чем заполнить стенд? Всё, что на нём сейчас, заменится; учётки, заведённые на стенде, останутся. Прод только читается." \
            prod "Свежие с прода — прямо сейчас" \
            date "Ночная копия прода на дату")
    else
        choice=$(ui_menu "Данные стенда" \
            "Чем заполнить стенд? Всё, что на нём сейчас, заменится; учётки, заведённые на стенде, останутся. Рабочая база только читается." \
            local "Копия локальной базы — прямо сейчас" \
            file "Снимок базы из папки backups/")
    fi
    case "$choice" in
        prod | local) from=$choice ;;
        date)
            local days=() day
            while read -r day; do
                [ -n "$day" ] && days+=("$day" "$(day_text "$day")")
            done <<<"$(stand_days)"
            if [ "${#days[@]}" -eq 0 ]; then
                ui_show "Данные стенда" "Ночных копий в хранилище не нашла — бэкапы включены?"
                return 0
            fi
            day=$(ui_menu "Ночная копия" "Копия на какую ночь?" "${days[@]}")
            [ -n "$day" ] && from="date:$day"
            ;;
        file)
            local files=() file
            while read -r file; do
                [ -n "$file" ] && files+=("$file" "$(du -h "$BACKUP_DIR/$file" | cut -f1)")
            done <<<"$(find "$BACKUP_DIR" -maxdepth 1 -name '*.dump' -printf '%T@ %f\n' 2>/dev/null \
                | sort -rn | cut -d' ' -f2- | head -20)"
            if [ "${#files[@]}" -eq 0 ]; then
                ui_show "Данные стенда" "В папке backups/ нет снимков (*.dump)."
                return 0
            fi
            file=$(ui_menu "Снимок базы" "Какой снимок залить?" "${files[@]}")
            [ -n "$file" ] && from="file:$BACKUP_DIR/$file"
            ;;
    esac
    [ -n "$from" ] || return 0
    ui_confirm "Залить на стенд: $(stand_source_text "$from")?"$'\n\n'"Всё, что сейчас на стенде, заменится. Стенд будет недоступен несколько минут." \
        || return 0
    run_logged stand-data stand_data "$from"
}

# --- Включить, выключить, вход, журналы, удалить --------------------------------

stand_on() {
    local version
    version=$(stand_version)
    [ -n "$version" ] || {
        fail "на стенде ещё нет версии — сначала «Обновить»"
        return 1
    }
    stand_gate_ready || return 1
    ver "$version" dc up -d --no-build
    if wait_healthy; then
        done_msg "стенд включён"
        stand_where
        return 0
    fi
    fail "стенд не открылся — смотрите «Журналы стенда»"
}

stand_off() {
    dc stop
    done_msg "стенд выключен: по его адресу соединение обрывается, данные — на месте"
}

op_stand_onoff() {
    if stand_running; then
        ui_confirm "Выключить стенд? Данные и учётки останутся; включить — тем же пунктом." || return 0
        run_logged stand-off stand_off
    else
        run_logged stand-on stand_on
    fi
}

stand_logins_text() {
    if [ ! -f "$STAND_ENV" ]; then
        echo "Стенда ещё нет — «Обновить: поставить ветку» заведёт его."
        return
    fi
    stand_where
    printf '\n'
    printf '%s\n' \
        "Коллегам — свои учётки: на стенде «Настройки → Пользователи», роль «Линкбилдер»." \
        "Учётки, заведённые на стенде, переживают перезаливку данных." \
        "Входы прода на стенде не работают; кода из телефона стенд не спрашивает."
}

op_stand_logins() {
    ui_show "Вход на стенд" "$(stand_logins_text)"
}

stand_password() {
    local password
    password=$(random_hex 8)
    sed -i "s/^STAND_ADMIN_PASSWORD=.*/STAND_ADMIN_PASSWORD=$password/" "$STAND_ENV"
    ver "$(stand_version)" dc run --rm --no-deps -T app python manage.py stand admin
    done_msg "новый пароль $STAND_ADMIN: $password"
}

op_stand_password() {
    if ! stand_running; then
        ui_show "Пароль" "Стенд выключен — сначала включите."
        return 0
    fi
    ui_confirm "Сменить пароль $STAND_ADMIN? Старый перестанет подходить сразу." || return 0
    run_logged stand-password stand_password
}

op_stand_logs() {
    local service
    service=$(ui_menu "Журналы стенда" "Чей журнал открыть? Выход из журнала — Ctrl+C." \
        app "Сайт стенда" \
        worker "Очередь стенда (загрузки)" \
        postgres "База стенда")
    [ -n "$service" ] || return 0
    clear
    trap 'true' INT
    dc logs --tail 200 -f "$service" || true
    trap - INT
}

stand_remove() {
    dc down -v --remove-orphans
    git -C "$ROOT" worktree remove --force "$STAND_SRC" 2>/dev/null || true
    git -C "$ROOT" worktree prune
    rm -rf "$STAND_DIR" "$STAND_ENV"
    done_msg "стенд удалён: контейнеры, база, файлы, настройки; в следующий раз — новый пароль"
}

op_stand_remove() {
    ui_confirm_word "Удалить стенд целиком: базу, файлы, учётки, настройки? Прод не затрагивается." УДАЛИТЬ \
        || return 0
    run_logged stand-remove stand_remove
}

# --- Состояние и меню ------------------------------------------------------------

stand_header() {
    local state version
    if [ ! -f "$STAND_ENV" ]; then
        echo "Стенда ещё нет — «Обновить» заведёт его."
        return
    fi
    version=$(stand_version)
    if stand_running; then state="Включён"; else state="Выключен"; fi
    printf '%s · версия %s (%s)\n%s' "$state" "${version:-нет}" "$(stand_state branch)" "$(stand_home)"
}

stand_status_text() {
    stand_header
    printf '\n\n'
    if stand_running; then
        printf 'Данные: %s\n\n' "$(stand_data_text)"
        dc ps --format 'table {{.Service}}\t{{.Status}}' 2>/dev/null || true
        printf '\nПамять:\n'
        # shellcheck disable=SC2046  # id контейнеров — словами
        docker stats --no-stream --format '{{.Name}}\t{{.MemUsage}}' $(dc ps -q) 2>/dev/null || true
    fi
    printf '\nОбновлён: %s\n' "$(stand_state updated)"
}

op_stand_status() {
    if [ "$INTERACTIVE" = 1 ]; then
        ui_show "Состояние стенда" "$(stand_status_text)"
    else
        stand_status_text
    fi
}

stand_menu() {
    local choice data
    if on_server; then data="Данные: свежие с прода или ночная копия на дату"; else
        data="Данные: копия локальной базы или снимок из backups/"; fi
    while true; do
        choice=$(ui_menu "SEO-система · ТЕСТОВЫЙ СТЕНД" "$(stand_header)" \
            status "Состояние стенда" \
            update "Обновить: поставить ветку" \
            data "$data" \
            onoff "Включить / выключить" \
            logins "Вход: адрес, логин, пароль" \
            password "Сменить пароль администратора стенда" \
            logs "Журналы стенда" \
            remove "Удалить стенд целиком" \
            quit "Назад")
        case "$choice" in
            status) op_stand_status ;;
            update) op_stand_update || true ;;
            data) op_stand_data || true ;;
            onoff) op_stand_onoff || true ;;
            logins) op_stand_logins ;;
            password) op_stand_password || true ;;
            logs) op_stand_logs || true ;;
            remove) op_stand_remove || true ;;
            quit | "") return 0 ;;
        esac
    done
}

# Меню стенда из меню сервера или локальной версии: свой режим — в подоболочке,
# режим основного меню не меняется.
op_stand() {
    (
        # shellcheck disable=SC2034  # MODE читают dc и остальные части пульта
        MODE=stand
        stand_menu
    ) || true
}

# Действие без меню: deploy/seo stand --run <действие>.
stand_run_action() {
    case "$1" in
        status) op_stand_status ;;
        update) stand_update "${SEO_STAND_BRANCH:-main}" ;;
        data) stand_data "${SEO_STAND_FROM:?задайте SEO_STAND_FROM: prod, local, date:<день>, file:<путь>}" ;;
        on) stand_on ;;
        off) stand_off ;;
        logins) stand_logins_text ;;
        password) stand_password ;;
        days) stand_days ;;
        remove)
            ui_confirm_word "удаление стенда" УДАЛИТЬ
            stand_remove
            ;;
        *)
            echo "Нет действия стенда «$1»." >&2
            return 2
            ;;
    esac
}
