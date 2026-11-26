#!/usr/bin/env python3
import argparse
import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "other-apps.json"
INDEX_PATH = ROOT / "index.html"
START_MARKER = "<!-- APP_DIRECTORY_START -->"
END_MARKER = "<!-- APP_DIRECTORY_END -->"


def escaped(value):
    return html.escape(value, quote=True)


def localized_value(record, key, slug):
    values = record.get(key)
    if not isinstance(values, dict):
        raise ValueError(f"{slug}: {key} must define zh and en")
    result = {}
    for locale in ("zh", "en"):
        value = values.get(locale)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{slug}: {key}.{locale} is required")
        result[locale] = value.strip()
    return result


def render_section(directory):
    title = localized_value(directory, "title", "directory")
    apps = directory.get("apps")
    if not isinstance(apps, list) or not apps:
        raise ValueError("directory must contain at least one app")

    lines = [
        '    <section class="app-directory" aria-labelledby="app-directory-title">',
        '      <h2 class="section-title app-directory-title" id="app-directory-title" data-app-directory-title'
        f' data-title-zh="{escaped(title["zh"])}" data-title-en="{escaped(title["en"])}">{escaped(title["zh"])}</h2>',
        '      <div class="app-directory-grid">'
    ]

    slugs = set()
    for app in apps:
        slug = app.get("slug")
        if not isinstance(slug, str) or not slug.strip() or slug in slugs:
            raise ValueError("every app must have a unique slug")
        slugs.add(slug)
        name = localized_value(app, "name", slug)
        description = localized_value(app, "description", slug)
        url = localized_value(app, "url", slug)
        icon = app.get("icon")
        icon_source = app.get("iconSource")
        if not isinstance(icon, str) or not icon.startswith("assets/apps/") or ".." in Path(icon).parts:
            raise ValueError(f"{slug}: icon must be a local assets/apps path")
        if not (ROOT / icon).is_file():
            raise ValueError(f"{slug}: icon file does not exist: {icon}")
        if not isinstance(icon_source, str) or not icon_source.startswith("https://"):
            raise ValueError(f"{slug}: iconSource must be an https URL")
        for locale, address in url.items():
            if not address.startswith("https://"):
                raise ValueError(f"{slug}: url.{locale} must use https")

        lines.extend([
            f'        <article class="app-directory-card" data-app-slug="{escaped(slug)}">',
            '          <div class="app-directory-card__heading">',
            f'            <img class="app-directory-icon" src="/{escaped(icon)}" alt="" width="64" height="64" loading="lazy" decoding="async">',
            '            <h3><a href="{zh}" data-app-card-link data-name-zh="{name_zh}" data-name-en="{name_en}"'
            ' data-url-zh="{url_zh}" data-url-en="{url_en}" translate="no">{name_zh}</a></h3>'.format(
                name_zh=escaped(name["zh"]),
                name_en=escaped(name["en"]),
                url_zh=escaped(url["zh"]),
                url_en=escaped(url["en"]),
                zh=escaped(url["zh"]),
                icon=escaped(icon)
            ),
            '          </div>',
            '          <p data-app-card-description data-description-zh="{description_zh}"'
            ' data-description-en="{description_en}">{description_zh}</p>'.format(
                description_zh=escaped(description["zh"]),
                description_en=escaped(description["en"])
            ),
            '        </article>'
        ])

    lines.extend([
        '      </div>',
        '    </section>'
    ])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Generate static app-directory HTML.")
    parser.add_argument("--check", action="store_true", help="fail if index.html is out of date")
    args = parser.parse_args()

    try:
        directory = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        source = INDEX_PATH.read_text(encoding="utf-8")
        if source.count(START_MARKER) != 1 or source.count(END_MARKER) != 1:
            raise ValueError("index.html must contain one app-directory marker pair")
        start = source.index(START_MARKER)
        end = source.index(END_MARKER)
        if end <= start:
            raise ValueError("app-directory markers are out of order")

        generated = (
            source[:start]
            + START_MARKER
            + "\n"
            + render_section(directory)
            + "\n    "
            + END_MARKER
            + source[end + len(END_MARKER):]
        )
        if args.check:
            if generated != source:
                raise ValueError("index.html app directory is stale; run scripts/generate-app-directory.py")
            print("App directory HTML is up to date.")
        else:
            INDEX_PATH.write_text(generated, encoding="utf-8")
            print("Generated static app directory in index.html.")
    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"App directory generation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
