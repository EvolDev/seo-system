"""Чтение загруженного файла: таблица строк, строка заголовков, колонки.

Прайсы приходят в xlsx и csv: CSV — в UTF-8 (с BOM и без), Windows-1251
или UTF-16 (так выгружает Ahrefs), с разделителем `,`, `;` или табуляцией.
Над заголовком бывают заголовок листа и пустые строки — строка заголовков
ищется сама. Колонка без заголовка, но со значениями получает имя по букве
(«Колонка E»): из файла ничего не теряется (ADR-041).

Список из одних доменов (E1-09) — одна колонка: с заголовком, который узнаётся
(«Сайт»), или вовсе без него. Тогда строки заголовков нет (`NO_HEADER`), а
колонка называется «Площадка».
"""

import csv
import datetime as dt
import io
import re
import warnings
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import IO, Any

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

# Строку заголовков ищем среди первых строк файла.
HEADER_SEARCH_ROWS = 20
# Сколько первых значений колонки показать человеку на шаге разметки.
SAMPLES = 3
# Строки заголовков нет: файл — один столбец доменов.
NO_HEADER = 0
DOMAIN_HEADER = "Площадка"

_SPACES = re.compile(r"\s+")
_DOMAIN = re.compile(r"^(?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)+(?:[/?#]\S*)?$", re.IGNORECASE)


class FileError(Exception):
    """Файл не прочитать: формат, кодировка, пустой. Текст — для человека."""


# С этого числа целое в формате «#,##0» показывается с разделителем разрядов.
GROUP = 1000


class Grouped(float):
    """Целое из xlsx в формате с разделителем разрядов («#,##0»): 197 393.

    Для метрик это обычное число. Но в файле размещений так выглядят цены,
    набранные с точкой и тремя цифрами после неё: таблица приняла точку за
    разделитель разрядов и вместо 197,393 € сохранила 197 393. Деньги файла
    размещений читают такое число как 197,39 (ADR-051); в прайсах «1,200» —
    честные тысяча двести, там оно остаётся числом.
    """

    @property
    def shown(self) -> str:
        """Как его видит человек в таблице: «197.393»."""
        return f"{int(self):,}".replace(",", ".")


@dataclass(frozen=True)
class Column:
    """Колонка файла. `key` — по нему разметка запоминается у продавца."""

    index: int
    letter: str
    header: str  # как в файле; у колонки без заголовка — «Колонка E»
    key: str
    samples: tuple[str, ...]
    filled: int  # непустых значений в данных

    @property
    def is_empty(self) -> bool:
        return self.filled == 0


@dataclass(frozen=True)
class Row:
    line: int  # номер строки в файле — по нему человек найдёт её
    cells: tuple[object, ...]

    def get(self, index: int) -> object:
        return self.cells[index] if index < len(self.cells) else None


@dataclass(frozen=True)
class Table:
    header_row: int
    columns: tuple[Column, ...]
    rows: tuple[Row, ...]  # только непустые строки под заголовком
    blank_rows: int


def header_key(header: str) -> str:
    """Заголовок для сравнения: без регистра и лишних пробелов."""
    return _SPACES.sub(" ", header.replace("\xa0", " ")).strip().lower()


def is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def show(value: object) -> str:
    """Значение ячейки строкой: как его увидит человек и как оно ляжет в «прочие данные»."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, dt.datetime):
        return f"{value:%d.%m.%Y}" if value.time() == dt.time.min else f"{value:%d.%m.%Y %H:%M}"
    if isinstance(value, dt.date):
        return f"{value:%d.%m.%Y}"
    return str(value).strip()


SheetRows = list[tuple[object, ...]]


def read_rows(
    path: Path, pick: Callable[[SheetRows], bool] | None = None, *, sheet: str | None = None
) -> SheetRows:
    """Все строки листа xlsx или файла csv, как есть.

    Лист — названный `sheet`, иначе первый, который узнаёт `pick` (в книге
    анкоров нужный лист — четвёртый); не узнал ни один или `pick` нет — первый
    непустой.
    """
    if not path.is_file():
        raise FileError(f"Файл не найден: {path.name}")
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        first: SheetRows | None = None
        # Листы читаются по одному и дальше нужного не идут: в книге бывает
        # по 45 000 строк на листе.
        for title, rows in _iter_sheets(path):
            if sheet is not None:
                if title == sheet:
                    return rows
                continue
            if pick is None or pick(rows):
                return rows
            if first is None:
                first = rows
        if sheet is not None:
            raise FileError(f"В книге нет листа «{sheet}».")
        return first or []
    if suffix in (".csv", ".txt", ".tsv"):
        return _read_csv(path.read_bytes())
    raise FileError(f"Формат «{suffix or path.name}» не поддерживается — нужен xlsx или csv.")


def read_table(
    path: Path,
    *,
    header_row: int | None = None,
    is_header: Callable[[Sequence[str]], bool] | None = None,
    pick_sheet: bool = False,
    sheet: str | None = None,
) -> Table:
    """Таблица файла. Строка заголовков — заданная или найденная сама.

    `is_header` — узнаёт заголовок по значениям ячеек (например, есть
    колонка «площадка» по словарю синонимов). Не узнал ни одну строку —
    берётся первая строка хотя бы с двумя непустыми ячейками. `sheet` — лист
    книги по названию (лист анкоров региона, ADR-075).
    """
    pick = recognized(is_header) if pick_sheet and is_header is not None else None
    rows = read_rows(path, pick, sheet=sheet)
    if not any(not is_blank(cell) for row in rows for cell in row):
        raise FileError("Файл пустой.")
    if header_row is None:
        header_row = find_header_row(rows, is_header)
    elif header_row != NO_HEADER and not 1 <= header_row <= len(rows):
        raise FileError(f"В файле нет строки {header_row}.")
    header_cells: Sequence[object] = (
        (DOMAIN_HEADER,) if header_row == NO_HEADER else rows[header_row - 1]
    )
    data: list[Row] = []
    blank = 0
    for number, cells in enumerate(rows[header_row:], start=header_row + 1):
        if all(is_blank(cell) for cell in cells):
            blank += 1
            continue
        data.append(Row(number, tuple(cells)))
    width = max([len(header_cells), *(_used_width(row.cells) for row in data)])
    columns = _columns(header_cells, data, width)
    return Table(header_row, columns, tuple(data), blank)


def find_header_row(
    rows: Sequence[Sequence[object]], is_header: Callable[[Sequence[str]], bool] | None
) -> int:
    candidates: list[int] = []
    singles: list[tuple[int, str]] = []
    for number, cells in enumerate(rows[:HEADER_SEARCH_ROWS], start=1):
        texts = [show(cell) for cell in cells if not is_blank(cell)]
        # Строка с одной ячейкой — заголовок листа («sites»), а не колонок.
        if len(texts) < 2:
            if texts:
                singles.append((number, texts[0]))
            continue
        if is_header is not None and is_header(texts):
            return number
        candidates.append(number)
    if candidates:
        return candidates[0]
    # Ни одной строки из двух ячеек — список в один столбец: доменов, с заголовком
    # («Сайт») или без него.
    for number, text in singles:
        if is_header is not None and is_header([text]):
            return number
    if singles and all(_DOMAIN.match(text) for _, text in singles):
        return NO_HEADER
    raise FileError("Не нашлась строка заголовков: в первых строках нет двух заполненных ячеек.")


def _used_width(cells: Sequence[object]) -> int:
    for index in range(len(cells), 0, -1):
        if not is_blank(cells[index - 1]):
            return index
    return 0


def _columns(header_cells: Sequence[object], data: Sequence[Row], width: int) -> tuple[Column, ...]:
    columns: list[Column] = []
    seen: dict[str, int] = {}
    for index in range(width):
        letter = get_column_letter(index + 1)
        values = [row.get(index) for row in data]
        filled = [show(value) for value in values if not is_blank(value)]
        header = show(header_cells[index]) if index < len(header_cells) else ""
        if not header:
            if not filled:
                # Ни заголовка, ни значений — пустой разделитель, его нет.
                continue
            header = f"Колонка {letter}"
        key = header_key(header)
        # Два одинаковых заголовка — разные колонки: «Price» и «Price (2)».
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            header = f"{header} ({seen[key]})"
            key = header_key(header)
        columns.append(
            Column(
                index=index,
                letter=letter,
                header=header,
                key=key,
                samples=tuple(filled[:SAMPLES]),
                filled=len(filled),
            )
        )
    return tuple(columns)


def recognized(is_header: Callable[[Sequence[str]], bool]) -> Callable[[SheetRows], bool]:
    """Лист узнан: в первых строках есть строка заголовков, которую узнаёт `is_header`."""

    def pick(rows: SheetRows) -> bool:
        for cells in rows[:HEADER_SEARCH_ROWS]:
            texts = [show(cell) for cell in cells if not is_blank(cell)]
            if len(texts) >= 2 and is_header(texts):
                return True
        return False

    return pick


def read_sheets(path: Path) -> list[tuple[str, SheetRows]]:
    """Непустые листы книги: название и строки. CSV — один лист без названия."""
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        return [("", read_rows(path))]
    return list(_iter_sheets(path))


def _iter_sheets(path: Path) -> Iterator[tuple[str, SheetRows]]:
    try:
        with warnings.catch_warnings():
            # Проверку данных и условное форматирование openpyxl не читает и
            # предупреждает об этом — нам они не нужны.
            warnings.filterwarnings("ignore", category=UserWarning)
            workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as error:
        raise FileError(f"Не удалось открыть xlsx: {error}") from error
    try:
        for sheet in workbook.worksheets:
            # Лист в режиме «только чтение» разбирается при обходе — там же
            # openpyxl и предупреждает; глушим на время чтения листа, не дольше.
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=UserWarning)
                rows: SheetRows = [
                    tuple(_cell_value(cell) for cell in row) for row in sheet.iter_rows()
                ]
            if any(not is_blank(cell) for row in rows for cell in row):
                yield sheet.title, rows
    finally:
        workbook.close()


def _cell_value(cell: Any) -> object:
    """Значение ячейки; целое в формате с разделителем разрядов — `Grouped`."""
    value = cell.value
    if isinstance(value, bool) or not isinstance(value, int | float):
        return value
    number_format = str(getattr(cell, "number_format", "") or "").split(";", 1)[0]
    grouped = "#,##0" in number_format and "." not in number_format
    if grouped and float(value).is_integer() and abs(value) >= GROUP:
        return Grouped(value)
    return value


def read_column_sample(
    file: IO[Any], suffix: str, sheet: int, header_row: int, max_columns: int
) -> tuple[list[str], list[str], list[list[str]], str | None]:
    """Заголовок и до 25 последних непустых строк для колонок без названия."""

    def sample(rows: Iterator[Sequence[object]]) -> tuple[list[str], list[list[str]]]:
        header = next(islice(rows, header_row - 1, header_row), ())
        if not header or all(is_blank(v) for v in header):
            return [], []
        if len(header) > max_columns:
            return [show(v) for v in header], []
        headers = [show(v) for v in header]
        tail: deque[list[str]] = deque(maxlen=25)
        if not all(headers):
            for row in rows:
                cells = [show(v).strip() for v in row[: len(headers)]]
                if any(cells):
                    tail.append(cells)
        return headers, list(tail)

    if suffix != ".xlsx":
        text = _decode(file.read())
        stream = io.StringIO(text, newline="")
        delimiter = _delimiter(
            "".join(islice(stream, header_row - 1, header_row - 1 + HEADER_SEARCH_ROWS))
        )
        stream.seek(0)
        try:
            headers, samples = sample(csv.reader(stream, delimiter=delimiter))
        except csv.Error as error:
            raise FileError(f"Не удалось прочитать строку CSV: {error}") from error
        return ["CSV"], headers, samples, delimiter

    try:
        workbook = load_workbook(file, read_only=True, data_only=True)
    except Exception as error:
        raise FileError(f"Не удалось открыть XLSX: {error}") from error
    try:
        names = [ws.title for ws in workbook.worksheets]
        if not 0 <= sheet < len(names):
            raise FileError("Выберите лист книги.")
        rows = workbook.worksheets[sheet].iter_rows(values_only=True)
        headers, samples = sample(rows)
        return names, headers, samples, None
    finally:
        workbook.close()


def _read_csv(raw: bytes) -> list[tuple[object, ...]]:
    text = _decode(raw)
    sample = "\n".join(text.splitlines()[:HEADER_SEARCH_ROWS])
    delimiter = _delimiter(sample)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    return [tuple(row) for row in reader]


def _decode(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        # UTF-16 с меткой порядка байт — выгрузки Ahrefs.
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        # Не UTF-8 — значит, Excel под Windows сохранил в Windows-1251.
        return raw.decode("cp1251", errors="replace")


def _delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        # Sniffer не уверен (одна колонка, кавычки) — разделитель, которого больше.
        counts = {d: sample.count(d) for d in (";", "\t", ",")}
        return max(counts, key=lambda d: counts[d]) if any(counts.values()) else ","
