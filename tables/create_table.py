import argparse
import logging
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse

from tabulate import tabulate

from library import (
    ROOT,
    Source,
    load_categories,
    load_sources,
    parse_semesters,
    split_urls,
    validate_sources,
)

logger = logging.getLogger(__name__)

TEMPLATE = ["author", "title", "year", "url"]
KEYS_HEADERS = {
    "author": "Автор",
    "title": "Название",
    "year": "Год",
    "url": "Ссылки",
}
BEGIN_MARKER = "<!-- BEGIN GENERATED LITERATURE -->"
END_MARKER = "<!-- END GENERATED LITERATURE -->"
LITERATURE_BLOCK = re.compile(
    rf"{re.escape(BEGIN_MARKER)}.*?{re.escape(END_MARKER)}",
    re.DOTALL,
)

CLOUD_SERVICE_DOMAINS = {
    "drive.google.com": "Диск",
    "docs.google.com": "Диск",
    "drive.usercontent.google.com": "Диск",
    "yadi.sk": "Диск",
    "disk.yandex.ru": "Диск",
    "cloud.mail.ru": "Диск",
    "dropbox.com": "Диск",
    "1drv.ms": "Диск",
    "onedrive.live.com": "Диск",
    "icloud.com": "Диск",
    "github.com": "GitHub",
    "gist.github.com": "GitHub",
    "raw.githubusercontent.com": "GitHub",
    "github.io": "GitHub",
    "githubusercontent.com": "GitHub",
}


def check_type_url(url: str) -> str:
    address = (urlparse(url).hostname or "").lower()
    if address.startswith("www."):
        address = address[4:]
    return CLOUD_SERVICE_DOMAINS.get(address, "Ссылка")


def get_links(urls: str | list[str]) -> str:
    if isinstance(urls, str):
        urls = split_urls(urls)
    return "<br>".join(
        f"[`[{check_type_url(url)}]`]({url})" for url in urls if url.strip()
    )


def escape_cell(value: object) -> str:
    return str(value).strip().replace("\n", " ").replace("|", "\\|")


def create_table_bib_md(
    table: list[dict], template_cols: list[str] | None = None
) -> str:
    template_cols = template_cols or TEMPLATE
    headers = ["№"] + [KEYS_HEADERS.get(column, column) for column in template_cols]
    data = []
    for number, row in enumerate(table, start=1):
        values = [number]
        for column in template_cols:
            value = row.get(column, "")
            if column == "url":
                cell = get_links(str(value)) or "—"
            elif column == "title":
                cell = escape_cell(value) or "—"
                edition = escape_cell(row.get("number", ""))
                if edition:
                    cell += f" [{edition}]"
            else:
                cell = escape_cell(value) or "—"
            values.append(cell)
        data.append(values)
    return tabulate(data, headers=headers, tablefmt="github")


def write_if_changed(path: Path, content: str) -> None:
    content = content.rstrip() + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    logger.info("Обновлена страница %s", path)


def source_sort_key(source: Source) -> tuple[str, str, str, str]:
    entry = source.entry
    return (
        entry.get("author", "").casefold(),
        entry.get("year", ""),
        entry.get("title", "").casefold(),
        entry.get("ID", ""),
    )


def create_library_page(root: Path, categories, sources: list[Source]) -> None:
    grouped = defaultdict(list)
    for source in sources:
        grouped[source.category].append(source)

    message = """На этой странице вы найдете разнообразные учебники, методические пособия и другие полезные материалы, которые могут вам пригодиться в работе.

Если вы используете $\\LaTeX$ и вам нужно добавить ресурс в библиографию, исходные `.bib`-файлы доступны на GitHub в [каталоге sources](https://github.com/SerKin0/base-rf-slf/tree/main/tables/sources)."""
    content = ["# Библиотека", "", message]
    for slug, category in categories.items():
        entries = sorted(grouped.get(slug, []), key=source_sort_key)
        if not entries:
            continue
        table = create_table_bib_md([source.entry for source in entries])
        content.extend(["", f"## {category.note}", "", table])
        logger.info("Создан раздел '%s' (%s шт.)", category.note, len(entries))

    write_if_changed(
        root / "docs/source/bibliography/metodichkas/main.md",
        "\n".join(content),
    )


def literature_block(entries: list[Source]) -> str:
    table = create_table_bib_md([source.entry for source in entries])
    return f"{BEGIN_MARKER}\n## Литература / Учебники\n\n{table}\n{END_MARKER}"


def update_course_pages(root: Path, categories, sources: list[Source]) -> None:
    pages = defaultdict(list)
    for source in sources:
        course = categories[source.category].course
        for semester in parse_semesters(source.entry.get("semesters")):
            page = (
                root
                / "docs/source"
                / f"semester_{semester}"
                / course
                / "main.md"
            )
            pages[page].append(source)

    existing_pages = set(
        (root / "docs/source").glob("semester_*/**/main.md")
    )
    for page in sorted(existing_pages):
        original = page.read_text(encoding="utf-8")
        entries = sorted(pages.get(page, []), key=source_sort_key)
        if entries:
            block = literature_block(entries)
            if LITERATURE_BLOCK.search(original):
                content = LITERATURE_BLOCK.sub(lambda _: block, original)
            else:
                content = original.rstrip() + "\n\n" + block + "\n"
        elif LITERATURE_BLOCK.search(original):
            content = LITERATURE_BLOCK.sub("", original)
        else:
            continue
        write_if_changed(page, content)
        if entries:
            logger.info("Обновлена литература: %s (%s шт.)", page, len(entries))


def generate(root: Path = ROOT) -> None:
    categories = load_categories(root)
    sources = load_sources(root, categories)
    errors = validate_sources(sources, categories, root)
    if errors:
        raise ValueError("Ошибки в библиотеке:\n" + "\n".join(errors))
    create_library_page(root, categories, sources)
    update_course_pages(root, categories, sources)
    logger.info("Обработано источников: %s", len(sources))


def main() -> int:
    parser = argparse.ArgumentParser(description="Генерация Markdown из BibTeX")
    parser.add_argument("--root", type=Path, default=ROOT, help="Корень репозитория")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        generate(args.root.resolve())
    except (ValueError, OSError) as error:
        logger.error("%s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
