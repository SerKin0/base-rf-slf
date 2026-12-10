import argparse
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import bibtexparser
from bibtexparser.bibdatabase import BibDatabase
from bibtexparser.bwriter import BibTexWriter
from tabulate import tabulate

ROOT = Path(__file__).resolve().parent.parent
FIELD_ORDER = [
    "title",
    "author",
    "organization",
    "address",
    "year",
    "number",
    "pagetotal",
    "language",
    "url",
    "note",
    "semesters",
]
FIELD_LABELS = {
    "title": "Название",
    "author": "Автор",
    "organization": "Издательство/организация",
    "address": "Город",
    "year": "Год",
    "number": "Номер/издание",
    "pagetotal": "Количество страниц",
    "language": "Язык",
    "url": "Ссылки через запятую",
    "semesters": "Семестры (например, 3,4 или 3-4)",
}


@dataclass(frozen=True)
class Category:
    slug: str
    note: str
    course: str


@dataclass
class Source:
    category: str
    entry: dict
    path: Path


def load_categories(root: Path = ROOT) -> dict[str, Category]:
    with (root / "tables/categories.toml").open("rb") as file:
        data = tomllib.load(file)

    categories = {}
    notes = set()
    for slug, values in data.items():
        note = values.get("note", "").strip()
        if not note:
            raise ValueError(f"В категории '{slug}' не заполнено поле note")
        if note in notes:
            raise ValueError(f"Несколько категорий используют note '{note}'")
        notes.add(note)
        categories[slug] = Category(slug, note, values.get("course", "").strip())
    return categories


def read_bib_file(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as file:
        return bibtexparser.load(file).entries


def load_sources(
    root: Path = ROOT, categories: dict[str, Category] | None = None
) -> list[Source]:
    categories = categories or load_categories(root)
    sources_dir = root / "tables/sources"
    sources = []
    for path in sorted(sources_dir.glob("*.bib")):
        category = path.stem
        if category not in categories:
            raise ValueError(f"Для файла '{path}' нет категории в categories.toml")
        for entry in read_bib_file(path):
            sources.append(Source(category, entry, path))
    return sources


def write_entries(path: Path, entries: list[dict]) -> None:
    database = BibDatabase()
    database.entries = entries
    writer = BibTexWriter()
    writer.indent = "  "
    writer.align_values = True
    writer.display_order = FIELD_ORDER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(writer.write(database), encoding="utf-8")


def split_urls(value: str) -> list[str]:
    return [url.strip() for url in value.split(",") if url.strip()]


def parse_semesters(value: str | None) -> list[int]:
    if not value or not value.strip():
        return []

    semesters = []
    for part in value.split(","):
        part = part.strip()
        try:
            if "-" in part:
                start_text, end_text = part.split("-", maxsplit=1)
                start, end = int(start_text), int(end_text)
                if start > end:
                    raise ValueError
                semesters.extend(range(start, end + 1))
            else:
                semesters.append(int(part))
        except ValueError as error:
            raise ValueError(f"Некорректный список семестров: '{value}'") from error

    if any(semester < 1 or semester > 12 for semester in semesters):
        raise ValueError("Семестры должны быть числами от 1 до 12")
    return sorted(set(semesters))


def validate_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def validate_sources(
    sources: list[Source], categories: dict[str, Category], root: Path = ROOT
) -> list[str]:
    errors = []
    seen_keys = {}
    for source in sources:
        entry = source.entry
        key = entry.get("ID", "")
        location = f"{source.path.name}:{key or '<без ключа>'}"

        if not key.startswith(f"{source.category}-"):
            errors.append(f"{location}: ключ должен начинаться с '{source.category}-'")
        if key in seen_keys:
            errors.append(f"{location}: ключ уже используется в {seen_keys[key]}")
        else:
            seen_keys[key] = source.path.name

        category = categories[source.category]
        if entry.get("note", "").strip() != category.note:
            errors.append(f"{location}: note должен быть '{category.note}'")
        if not entry.get("title", "").strip():
            errors.append(f"{location}: не заполнено название")

        urls = split_urls(entry.get("url", ""))
        if not urls:
            errors.append(f"{location}: не указана ни одна ссылка")
        for url in urls:
            if not validate_url(url):
                errors.append(f"{location}: некорректный URL '{url}'")

        try:
            semesters = parse_semesters(entry.get("semesters"))
        except ValueError as error:
            errors.append(f"{location}: {error}")
            continue
        if semesters and not category.course:
            errors.append(f"{location}: для категории без предмета нельзя задавать семестры")
        for semester in semesters:
            page = (
                root
                / "docs/source"
                / f"semester_{semester}"
                / category.course
                / "main.md"
            )
            if not page.is_file():
                errors.append(f"{location}: страница не найдена: {page}")
    return errors


def next_key(category: str, sources: list[Source]) -> str:
    numbers = []
    pattern = re.compile(rf"^{re.escape(category)}-(\d+)$")
    for source in sources:
        match = pattern.match(source.entry.get("ID", ""))
        if match:
            numbers.append(int(match.group(1)))
    return f"{category}-{max(numbers, default=0) + 1:03d}"


def choose_category(categories: dict[str, Category]) -> str:
    slugs = list(categories)
    print("Категории:")
    for number, slug in enumerate(slugs, start=1):
        print(f"  {number}. {slug} — {categories[slug].note}")
    while True:
        choice = input("Выберите номер или название категории: ").strip()
        if choice in categories:
            return choice
        if choice.isdigit() and 1 <= int(choice) <= len(slugs):
            return slugs[int(choice) - 1]
        print("Неизвестная категория, попробуйте ещё раз.")


def prompt_field(field: str, current: str = "", required: bool = False) -> str:
    suffix = f" [{current}]" if current else ""
    while True:
        value = input(f"{FIELD_LABELS[field]}{suffix}: ").strip()
        value = value or current
        if value or not required:
            return value
        print("Это поле обязательно.")


def prompt_entry(entry: dict | None = None) -> dict:
    entry = entry or {}
    result = {"ENTRYTYPE": entry.get("ENTRYTYPE", "misc")}
    for field in FIELD_ORDER:
        if field == "note":
            continue
        current = entry.get(field, "")
        if field == "language" and not current:
            current = "russian"
        result[field] = prompt_field(
            field, current, required=field in ("title", "url")
        )

    for url in split_urls(result["url"]):
        if not validate_url(url):
            raise ValueError(f"Некорректный URL '{url}'")
    result["semesters"] = ",".join(
        str(semester) for semester in parse_semesters(result["semesters"])
    )
    return result


def ensure_valid(root: Path) -> tuple[dict[str, Category], list[Source]]:
    categories = load_categories(root)
    sources = load_sources(root, categories)
    errors = validate_sources(sources, categories, root)
    if errors:
        raise ValueError("Каталог содержит ошибки:\n" + "\n".join(errors))
    return categories, sources


def add_source(root: Path) -> None:
    categories, sources = ensure_valid(root)
    category = choose_category(categories)
    entry = prompt_entry()
    entry["ID"] = next_key(category, sources)
    entry["note"] = categories[category].note
    path = root / "tables/sources" / f"{category}.bib"
    entries = read_bib_file(path) if path.exists() else []
    entries.append(entry)
    write_entries(path, entries)
    print(f"Добавлен источник {entry['ID']} в {path}")


def edit_source(root: Path, key: str | None) -> None:
    _, sources = ensure_valid(root)
    key = key or input("Ключ источника: ").strip()
    matches = [source for source in sources if source.entry.get("ID") == key]
    if not matches:
        raise ValueError(f"Источник '{key}' не найден")
    selected = matches[0]
    print("Оставьте поле пустым, чтобы сохранить текущее значение.")
    updated = prompt_entry(selected.entry)
    updated["ID"] = key
    updated["note"] = selected.entry["note"]
    selected.entry.clear()
    selected.entry.update(updated)
    entries = [
        source.entry for source in sources if source.path == selected.path
    ]
    write_entries(selected.path, entries)
    print(f"Источник {key} обновлён")


def list_sources(root: Path, category: str | None, semester: int | None) -> None:
    categories = load_categories(root)
    sources = load_sources(root, categories)
    if category and category not in categories:
        raise ValueError(f"Неизвестная категория '{category}'")

    rows = []
    for source in sources:
        semesters = parse_semesters(source.entry.get("semesters"))
        if category and source.category != category:
            continue
        if semester is not None and semester not in semesters:
            continue
        rows.append(
            [
                source.entry.get("ID", ""),
                source.entry.get("title", ""),
                source.entry.get("year", ""),
                ",".join(map(str, semesters)) or "—",
            ]
        )
    print(tabulate(rows, headers=["Ключ", "Название", "Год", "Семестры"], tablefmt="github"))
    print(f"Всего: {len(rows)}")


def validate_command(root: Path) -> int:
    categories = load_categories(root)
    sources = load_sources(root, categories)
    errors = validate_sources(sources, categories, root)
    if errors:
        print("Обнаружены ошибки:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    files = len({source.path for source in sources})
    print(f"Проверено источников: {len(sources)} в {files} файлах. Ошибок нет.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Управление библиотекой сайта")
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="Корень репозитория (по умолчанию определяется автоматически)"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add", help="Добавить источник")
    add.set_defaults(handler=lambda args: add_source(args.root.resolve()))

    edit = commands.add_parser("edit", help="Изменить источник")
    edit.add_argument("key", nargs="?", help="Ключ, например philosophy-001")
    edit.set_defaults(
        handler=lambda args: edit_source(args.root.resolve(), args.key)
    )

    list_parser = commands.add_parser("list", help="Показать источники")
    list_parser.add_argument("--category", help="Фильтр по категории")
    list_parser.add_argument("--semester", type=int, help="Фильтр по семестру")
    list_parser.set_defaults(
        handler=lambda args: list_sources(
            args.root.resolve(), args.category, args.semester
        )
    )

    validate = commands.add_parser("validate", help="Проверить источники")
    validate.set_defaults(handler=lambda args: validate_command(args.root.resolve()))
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        result = args.handler(args)
        return result or 0
    except (ValueError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nОперация отменена.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
