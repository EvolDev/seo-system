"""Окно «Выгрузить ▾» у «Анкоров» и «Безанкоров»: колонки — как в таблице экрана.

Общее окно выгрузки списков (`config.export`, ADR-053): галочки колонок
запоминаются в сессии у каждого экрана своими, строки — тот же отбор и порядок,
что у списка, все страницы. Кнопка «Экспорт в Excel» в строке действий
«Анкоров» (`anchor_export`) остаётся — это формат переноса из четырёх колонок.
"""

import datetime as dt
from collections.abc import Callable, Iterator, Sequence, Set
from decimal import Decimal

from django.db.models import QuerySet

from apps.keywords.models import NAKED_TYPES, AnchorType, KeywordCoverage
from apps.sites.languages import language_name
from config import export

_NAKED = {str(kind) for kind in NAKED_TYPES}

# Ключ галочки → её подпись и раздел в окне.
_TITLES: dict[str, tuple[str, str]] = {
    "anchor": ("Анкор", "Анкор"),
    "activity": ("Активность", "Анкор"),
    "language": ("Язык", "Анкор"),
    "kind": ("Вид", "Анкор"),
    "url": ("URL", "Анкор"),
    "volume": ("Volume", "Спрос"),
    "global": ("Global", "Спрос"),
    "positions": ("Позиции по датам", "Спрос"),
    "share": ("Цель", "Доли"),
    "placed": ("Placed", "Ссылки"),
    "waiting": ("Waiting", "Ссылки"),
    "fact": ("Факт", "Доли"),
    "tool": ("Tool", "Страница"),
    "page_type": ("Page type", "Страница"),
}

Getter = Callable[[KeywordCoverage], export.Value]


def choices(keys: Sequence[str]) -> list[export.Choice]:
    return [export.Choice(key, *_TITLES[key]) for key in keys]


def activity(row: KeywordCoverage) -> str:
    return "Активен" if row.is_active else "Неактивен"


def kind_text(row: KeywordCoverage) -> str:
    """«Вид» «Анкоров» без оформления: «бренд · немецкий · 5%»; не безанкор — пусто."""
    if row.anchor_type not in _NAKED:
        return ""
    label = AnchorType(row.anchor_type).label.lower()
    if row.language:
        label += f" · {language_name(row.language)}"
    if row.share is not None:
        label += f" · {f'{row.share.normalize():f}'.replace('.', ',')}%"
    return label


def naked_kind(row: KeywordCoverage) -> str:
    return AnchorType(row.anchor_type).label if row.anchor_type else ""


def anchors_layout(dates: Sequence[dt.date]) -> list[tuple[str, export.Column, Getter]]:
    """Колонки «Анкоров» в порядке таблицы; позиций — по одной на дату снимка."""
    layout: list[tuple[str, export.Column, Getter]] = [
        ("anchor", export.Column("Анкор", width=40), lambda r: r.keyword),
        ("activity", export.Column("Активность", width=12), activity),
        ("url", export.Column("URL", width=55), lambda r: r.target_url),
        ("volume", export.Column("Volume", export.Kind.INT), lambda r: r.volume),
        ("global", export.Column("Global", export.Kind.INT), lambda r: r.global_volume),
        ("placed", export.Column("Placed", export.Kind.INT, width=9), lambda r: r.links_placed),
        ("waiting", export.Column("Waiting", export.Kind.INT, width=9), lambda r: r.links_waiting),
    ]
    for index, date in enumerate(dates):
        layout.append(
            (
                "positions",
                export.Column(f"Pos {date:%d.%m}", export.Kind.INT, width=10),
                _position(index),
            )
        )
    layout += [
        ("tool", export.Column("Tool", width=20), lambda r: r.tool),
        ("page_type", export.Column("Page type", width=16), lambda r: r.page_type),
        ("kind", export.Column("Вид", width=24), kind_text),
    ]
    return layout


def naked_layout(
    *, with_language: bool, fact: Callable[[KeywordCoverage], Decimal | None]
) -> list[tuple[str, export.Column, Getter]]:
    """Колонки «Безанкоров» в порядке таблицы; «Язык» — только у «Все языки»."""
    layout: list[tuple[str, export.Column, Getter]] = [
        ("anchor", export.Column("Анкор", width=40), lambda r: r.keyword),
        ("activity", export.Column("Активность", width=12), activity),
    ]
    if with_language:
        layout.append(
            ("language", export.Column("Язык", width=14), lambda r: language_name(r.language or ""))
        )
    layout += [
        ("kind", export.Column("Вид", width=16), naked_kind),
        ("url", export.Column("URL", width=55), lambda r: r.target_url),
        ("share", export.Column("Цель, %", export.Kind.NUMBER, width=10), lambda r: r.share),
        ("placed", export.Column("Placed", export.Kind.INT, width=9), lambda r: r.links_placed),
        ("waiting", export.Column("Waiting", export.Kind.INT, width=9), lambda r: r.links_waiting),
        ("fact", export.Column("Факт, %", export.Kind.NUMBER, width=10), fact),
    ]
    return layout


def keys_of(layout: Sequence[tuple[str, export.Column, Getter]]) -> list[str]:
    """Ключи галочек раскладки — без повторов, в порядке колонок."""
    return list(dict.fromkeys(key for key, _, _ in layout))


def sheet(
    title: str,
    layout: Sequence[tuple[str, export.Column, Getter]],
    queryset: QuerySet[KeywordCoverage],
    wanted: Set[str],
) -> export.Sheet:
    kept = [(column, getter) for key, column, getter in layout if key in wanted]

    def rows() -> Iterator[list[export.Value]]:
        for row in queryset.iterator(chunk_size=500):
            yield [getter(row) for _, getter in kept]

    return export.Sheet(title, [column for column, _ in kept], rows())


def _position(index: int) -> Getter:
    def value(row: KeywordCoverage) -> export.Value:
        found = getattr(row, f"pos_{index}", None)
        return int(found) if found is not None else None

    return value
