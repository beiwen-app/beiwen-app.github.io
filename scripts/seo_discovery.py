#!/usr/bin/env python3
"""Validate sitemap/robots/IndexNow files and manage gated IndexNow submissions.

JS-only page updates are deliberately not guessed by git diff mapping; changes
that only touch JavaScript require a separate manual review and approval before
any discovery notification.
"""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from typing import Callable
import urllib.error
from urllib.parse import unquote, urlsplit
import urllib.request
import xml.etree.ElementTree as ET

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HOST = "beiwen-app.github.io"
DEFAULT_INDEXNOW_KEY = "49411edc4fac169c79b7c4d9012ee4f6"
INDEXNOW_ENDPOINT = "https://api.indexnow.org/indexnow"
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
HTTP_TIMEOUT_SECONDS = 20

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
KEY_RE = re.compile(r"^[A-Za-z0-9-]+$")

HttpGet = Callable[[str], tuple[int, str, bytes]]
HttpPost = Callable[[str, bytes, dict[str, str]], tuple[int, bytes]]

JS_ONLY_NOTE = (
    "JS-only page updates are deliberately not guessed and are excluded from "
    "automated HTML diff mapping; review and approve them manually if needed."
)


class DiscoveryError(Exception):
    """Raised when validation, git inspection, verification, or submission fails."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise DiscoveryError(f"unexpected HTTP redirect ({code}) to {newurl}")


def _validate_host(host: str) -> str:
    if not host or host != host.strip() or any(ch in host for ch in "/?# \t\r\n@\\"):
        raise DiscoveryError(f"invalid host: {host!r}")
    if ":" in host:
        raise DiscoveryError(f"host must not include a port: {host!r}")
    return host


def _validate_key_value(key: str) -> str:
    if not KEY_RE.match(key):
        raise DiscoveryError(f"invalid IndexNow key name: {key!r}")
    return key


def _resolve_within_root(root: Path, rel_path: str) -> Path:
    root_resolved = root.resolve()
    target = (root_resolved / rel_path).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError as error:
        raise DiscoveryError(f"path escapes repository root: {rel_path!r}") from error
    return target


def validate_key_content(text: str, expected_key: str) -> None:
    if text not in (expected_key, f"{expected_key}\n", f"{expected_key}\r\n"):
        raise DiscoveryError(
            f"IndexNow key file content does not match expected key {expected_key!r}"
        )


def validate_key_file(root: Path, key: str) -> Path:
    _validate_key_value(key)
    key_filename = f"{key}.txt"
    key_path = _resolve_within_root(root, key_filename)
    if not key_path.is_file():
        raise DiscoveryError(f"missing IndexNow key file: {key_filename}")
    try:
        text = key_path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise DiscoveryError(f"cannot read IndexNow key file {key_filename}: {error}") from error
    validate_key_content(text, key)
    return key_path


def url_to_local_path(loc: str, root: Path, expected_host: str) -> str:
    if not loc or loc != loc.strip():
        raise DiscoveryError(f"invalid or padded URL in sitemap: {loc!r}")
    if "?" in loc or "#" in loc:
        raise DiscoveryError(f"canonical URL must not contain query or fragment: {loc!r}")
    parsed = urlsplit(loc)
    if parsed.scheme != "https":
        raise DiscoveryError(f"canonical URL must use https: {loc!r}")
    if parsed.username is not None or parsed.password is not None:
        raise DiscoveryError(f"canonical URL must not include userinfo: {loc!r}")
    if parsed.netloc != expected_host:
        raise DiscoveryError(
            f"canonical URL host {parsed.netloc!r} does not match expected {expected_host!r}: {loc!r}"
        )

    decoded_path = unquote(parsed.path)
    if "\x00" in decoded_path or "\\" in decoded_path or "//" in decoded_path:
        raise DiscoveryError(f"canonical URL has invalid path characters: {loc!r}")
    if ".." in PurePosixPath(decoded_path).parts:
        raise DiscoveryError(f"canonical URL path must not contain '..': {loc!r}")

    if decoded_path in ("", "/"):
        rel_path = "index.html"
    elif decoded_path.endswith("/"):
        rel_path = f"{decoded_path.lstrip('/')}index.html"
    else:
        stripped = decoded_path.lstrip("/")
        candidate = _resolve_within_root(root, stripped)
        if candidate.is_dir():
            rel_path = f"{stripped}/index.html"
        else:
            rel_path = stripped

    target = _resolve_within_root(root, rel_path)
    if not target.is_file():
        raise DiscoveryError(f"canonical URL {loc!r} maps to missing file: {rel_path}")
    return rel_path


def parse_and_validate_sitemap_xml(
    root: Path,
    expected_host: str,
    today: date | None = None,
) -> list[dict[str, str | None]]:
    current_day = today if today is not None else date.today()
    sitemap_path = _resolve_within_root(root, "sitemap.xml")
    if not sitemap_path.is_file():
        raise DiscoveryError("missing sitemap.xml")

    try:
        raw_bytes = sitemap_path.read_bytes()
        xml_text = raw_bytes.decode("utf-8")
        tree = ET.fromstring(xml_text)
    except (OSError, UnicodeDecodeError, ET.ParseError) as error:
        raise DiscoveryError(f"invalid sitemap.xml: {error}") from error

    expected_root_tag = f"{{{SITEMAP_NS}}}urlset"
    url_tag = f"{{{SITEMAP_NS}}}url"
    loc_tag = f"{{{SITEMAP_NS}}}loc"
    lastmod_tag = f"{{{SITEMAP_NS}}}lastmod"

    if tree.tag != expected_root_tag:
        raise DiscoveryError(
            f"sitemap.xml root element must be {expected_root_tag!r}, got {tree.tag!r}"
        )

    children = list(tree)
    if not children:
        raise DiscoveryError("sitemap.xml contains no <url> entries")

    entries: list[dict[str, str | None]] = []
    seen_urls: set[str] = set()
    for index, node in enumerate(children, start=1):
        if node.tag != url_tag:
            raise DiscoveryError(
                f"sitemap.xml entry #{index} must be {url_tag!r}, got {node.tag!r}"
            )
        locs = node.findall(loc_tag)
        if len(locs) != 1:
            raise DiscoveryError(f"sitemap.xml entry #{index} must have exactly one <loc>")
        loc_text = locs[0].text
        if not isinstance(loc_text, str) or not loc_text or loc_text != loc_text.strip():
            raise DiscoveryError(f"sitemap.xml entry #{index} has invalid <loc> value")
        if loc_text in seen_urls:
            raise DiscoveryError(f"duplicate URL in sitemap.xml: {loc_text!r}")
        seen_urls.add(loc_text)

        local_path = url_to_local_path(loc_text, root, expected_host)

        lastmods = node.findall(lastmod_tag)
        if len(lastmods) > 1:
            raise DiscoveryError(f"sitemap.xml entry #{index} has multiple <lastmod> elements")
        lastmod_value: str | None = None
        if lastmods:
            raw_lastmod = lastmods[0].text
            if (
                not isinstance(raw_lastmod, str)
                or not raw_lastmod
                or raw_lastmod != raw_lastmod.strip()
            ):
                raise DiscoveryError(
                    f"sitemap.xml entry #{index} has empty or padded <lastmod>"
                )
            if not DATE_RE.match(raw_lastmod):
                raise DiscoveryError(
                    f"sitemap.xml entry #{index} has invalid <lastmod> format: {raw_lastmod!r}"
                )
            try:
                parsed_date = date.fromisoformat(raw_lastmod)
            except ValueError as error:
                raise DiscoveryError(
                    f"sitemap.xml entry #{index} has invalid <lastmod> date: {raw_lastmod!r}"
                ) from error
            if parsed_date > current_day:
                raise DiscoveryError(
                    f"sitemap.xml entry #{index} has future <lastmod> date: {raw_lastmod!r}"
                )
            lastmod_value = raw_lastmod

        entries.append({"loc": loc_text, "localPath": local_path, "lastmod": lastmod_value})

    return entries


def validate_sitemap_txt(root: Path, expected_urls: list[str]) -> None:
    txt_path = _resolve_within_root(root, "sitemap.txt")
    if not txt_path.is_file():
        raise DiscoveryError("missing sitemap.txt")
    try:
        text = txt_path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise DiscoveryError(f"cannot read sitemap.txt: {error}") from error

    lines = text.splitlines()
    if not lines:
        raise DiscoveryError("sitemap.txt is empty")

    seen: set[str] = set()
    for line_no, line in enumerate(lines, start=1):
        if not line or line != line.strip():
            raise DiscoveryError(f"sitemap.txt line {line_no} is blank or has extra whitespace")
        if line in seen:
            raise DiscoveryError(f"duplicate URL in sitemap.txt: {line!r}")
        seen.add(line)

    if lines != expected_urls:
        raise DiscoveryError("sitemap.txt URL list or order does not match sitemap.xml")


def validate_robots_txt(root: Path, expected_host: str) -> None:
    robots_path = _resolve_within_root(root, "robots.txt")
    if not robots_path.is_file():
        raise DiscoveryError("missing robots.txt")
    try:
        text = robots_path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise DiscoveryError(f"cannot read robots.txt: {error}") from error

    declared_sitemaps: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        directive, value = line.split(":", 1)
        if directive.strip().lower() == "sitemap":
            declared_sitemaps.append(value.strip())

    required = [
        f"https://{expected_host}/sitemap.xml",
        f"https://{expected_host}/sitemap.txt",
    ]
    missing = [url for url in required if url not in declared_sitemaps]
    if missing:
        raise DiscoveryError(
            f"robots.txt missing required Sitemap directive(s): {', '.join(missing)}"
        )


def check_site(
    root: Path = DEFAULT_ROOT,
    host: str = DEFAULT_HOST,
    key: str = DEFAULT_INDEXNOW_KEY,
    today: date | None = None,
) -> dict[str, object]:
    root_path = Path(root)
    valid_host = _validate_host(host)
    valid_key = _validate_key_value(key)

    entries = parse_and_validate_sitemap_xml(root_path, valid_host, today=today)
    urls = [str(entry["loc"]) for entry in entries]
    validate_sitemap_txt(root_path, urls)
    validate_robots_txt(root_path, valid_host)
    validate_key_file(root_path, valid_key)

    url_map = {str(entry["localPath"]): str(entry["loc"]) for entry in entries}
    return {
        "status": "ok",
        "mode": "check",
        "host": valid_host,
        "keyFile": f"{valid_key}.txt",
        "keyLocation": f"https://{valid_host}/{valid_key}.txt",
        "urlCount": len(urls),
        "urls": urls,
        "urlMap": url_map,
    }


def _run_git(root: Path, args: list[str], *, text: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=text,
        check=False,
        shell=False,
    )


def _validate_ref(ref: str, label: str) -> str:
    if (
        not isinstance(ref, str)
        or not ref
        or ref != ref.strip()
        or ref.startswith("-")
        or any(ch in ref for ch in " \t\r\n\x00")
    ):
        raise DiscoveryError(f"invalid {label} git ref: {ref!r}")
    return ref


def resolve_commit(root: Path, ref: str, label: str = "commit") -> str:
    clean_ref = _validate_ref(ref, label)
    result = _run_git(root, ["rev-parse", "--verify", f"{clean_ref}^{{commit}}"])
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit code {result.returncode}"
        raise DiscoveryError(f"cannot resolve {label} ref {clean_ref!r}: {detail}")
    sha = result.stdout.strip()
    if not FULL_SHA_RE.match(sha):
        raise DiscoveryError(f"resolved {label} ref is not a full commit SHA: {sha!r}")
    return sha


def ensure_ancestor(root: Path, before_sha: str, after_sha: str) -> None:
    result = _run_git(root, ["merge-base", "--is-ancestor", before_sha, after_sha])
    if result.returncode != 0:
        raise DiscoveryError(
            f"--before commit {before_sha} is not an ancestor of --after commit {after_sha}"
        )


def git_show_bytes(root: Path, commit_sha: str, rel_path: str) -> bytes:
    result = _run_git(root, ["show", f"{commit_sha}:{rel_path}"], text=False)
    if result.returncode != 0:
        stderr_text = result.stderr.decode("utf-8", errors="replace").strip()
        raise DiscoveryError(
            f"cannot read {rel_path!r} at commit {commit_sha}: {stderr_text or result.returncode}"
        )
    return result.stdout


def _parse_name_status_z(payload: bytes) -> list[tuple[str, str]]:
    if not payload:
        return []
    tokens = payload.decode("utf-8").split("\x00")
    if tokens and tokens[-1] == "":
        tokens.pop()
    if len(tokens) % 2 != 0:
        raise DiscoveryError("unexpected git diff --name-status --no-renames -z output")
    return [(tokens[i], tokens[i + 1]) for i in range(0, len(tokens), 2)]


def plan_discovery(
    before: str,
    after: str,
    root: Path = DEFAULT_ROOT,
    host: str = DEFAULT_HOST,
    key: str = DEFAULT_INDEXNOW_KEY,
    today: date | None = None,
) -> dict[str, object]:
    root_path = Path(root)
    checked = check_site(root=root_path, host=host, key=key, today=today)
    url_map: dict[str, str] = checked["urlMap"]  # type: ignore[assignment]
    ordered_urls: list[str] = checked["urls"]  # type: ignore[assignment]
    path_by_url = {url: path for path, url in url_map.items()}

    before_sha = resolve_commit(root_path, before, "before")
    after_sha = resolve_commit(root_path, after, "after")
    ensure_ancestor(root_path, before_sha, after_sha)

    diff = _run_git(
        root_path,
        ["diff", "--name-status", "--no-renames", "-z", before_sha, after_sha],
        text=False,
    )
    if diff.returncode != 0:
        stderr_text = diff.stderr.decode("utf-8", errors="replace").strip()
        raise DiscoveryError(f"git diff failed: {stderr_text or diff.returncode}")

    included_paths: set[str] = set()
    excluded: list[dict[str, str]] = []
    for status, rel_path in _parse_name_status_z(diff.stdout):
        if status not in ("A", "M"):
            excluded.append({"path": rel_path, "status": status, "reason": "removed_or_unsupported"})
        elif not rel_path.lower().endswith(".html"):
            excluded.append({"path": rel_path, "status": status, "reason": "non_html"})
        elif rel_path not in url_map:
            excluded.append(
                {"path": rel_path, "status": status, "reason": "noncanonical_or_not_in_sitemap"}
            )
        else:
            included_paths.add(rel_path)

    planned_urls = [url for url in ordered_urls if path_by_url[url] in included_paths]
    planned_files = [{"loc": url, "localPath": path_by_url[url]} for url in planned_urls]

    return {
        "status": "planned" if planned_urls else "no_changes",
        "mode": "dry_run",
        "submitted": False,
        "host": checked["host"],
        "keyFile": checked["keyFile"],
        "keyLocation": checked["keyLocation"],
        "before": before_sha,
        "after": after_sha,
        "urlList": planned_urls,
        "plannedFiles": planned_files,
        "excluded": excluded,
        "notes": [JS_ONLY_NOTE],
    }


def _default_http_get(url: str) -> tuple[int, str, bytes]:
    opener = urllib.request.build_opener(_NoRedirectHandler())
    req = urllib.request.Request(url, method="GET")
    try:
        with opener.open(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
            return int(resp.getcode()), str(resp.geturl()), resp.read()
    except urllib.error.HTTPError as error:
        return int(error.code), str(error.geturl()), error.read()


def _default_http_post(url: str, payload: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
    opener = urllib.request.build_opener(_NoRedirectHandler())
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with opener.open(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
            return int(resp.getcode()), resp.read()
    except urllib.error.HTTPError as error:
        return int(error.code), error.read()


def _verify_live_bytes(
    getter: HttpGet,
    url: str,
    expected_bytes: bytes,
    label: str,
) -> None:
    status, final_url, body = getter(url)
    if final_url != url:
        raise DiscoveryError(
            f"{label} URL redirected or changed host: expected {url!r}, got {final_url!r}"
        )
    if status != 200:
        raise DiscoveryError(f"{label} URL returned HTTP {status}: {url!r}")
    if body != expected_bytes:
        raise DiscoveryError(f"{label} live bytes do not exactly match git after commit: {url!r}")


def submit_plan(
    before: str,
    after: str,
    confirm_published: str,
    root: Path = DEFAULT_ROOT,
    host: str = DEFAULT_HOST,
    key: str = DEFAULT_INDEXNOW_KEY,
    today: date | None = None,
    http_get: HttpGet | None = None,
    http_post: HttpPost | None = None,
) -> dict[str, object]:
    root_path = Path(root)
    plan = plan_discovery(before=before, after=after, root=root_path, host=host, key=key, today=today)
    after_sha = str(plan["after"])

    if not isinstance(confirm_published, str) or confirm_published != after_sha:
        raise DiscoveryError(
            f"--confirm-published must exactly equal resolved full --after SHA {after_sha}"
        )

    head_sha = resolve_commit(root_path, "HEAD", "HEAD")
    if head_sha != after_sha:
        raise DiscoveryError(
            f"--after commit {after_sha} does not match local HEAD {head_sha}"
        )

    key_filename = str(plan["keyFile"])
    for rel_path in ("sitemap.xml", "sitemap.txt", "robots.txt", key_filename):
        local_bytes = _resolve_within_root(root_path, rel_path).read_bytes()
        committed_bytes = git_show_bytes(root_path, after_sha, rel_path)
        if local_bytes != committed_bytes:
            raise DiscoveryError(
                f"working tree file {rel_path!r} does not exactly match commit {after_sha}"
            )

    url_list: list[str] = plan["urlList"]  # type: ignore[assignment]
    if not url_list:
        return {
            **plan,
            "mode": "submit",
            "status": "no_changes",
            "submitted": False,
            "message": "No canonical HTML URLs changed; IndexNow submission skipped.",
        }

    getter = http_get if http_get is not None else _default_http_get
    poster = http_post if http_post is not None else _default_http_post

    key_url = str(plan["keyLocation"])
    committed_key_bytes = git_show_bytes(root_path, after_sha, key_filename)
    _verify_live_bytes(getter, key_url, committed_key_bytes, "IndexNow key")
    validate_key_content(committed_key_bytes.decode("utf-8"), key)

    planned_files: list[dict[str, str]] = plan["plannedFiles"]  # type: ignore[assignment]
    for item in planned_files:
        committed_html_bytes = git_show_bytes(root_path, after_sha, item["localPath"])
        _verify_live_bytes(getter, item["loc"], committed_html_bytes, "Canonical page")

    payload = json.dumps(
        {
            "host": str(plan["host"]),
            "key": key,
            "keyLocation": key_url,
            "urlList": url_list,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    status, _body = poster(
        INDEXNOW_ENDPOINT,
        payload,
        {"Content-Type": "application/json; charset=utf-8"},
    )
    if status not in (200, 202):
        raise DiscoveryError(
            f"IndexNow endpoint returned HTTP {status}; submission uncertain/failed, no retry performed"
        )

    return {
        **plan,
        "mode": "submit",
        "status": "notification_accepted_not_indexed",
        "submitted": True,
        "httpStatus": status,
        "endpoint": INDEXNOW_ENDPOINT,
        "message": "Notification accepted by IndexNow (NOT indexed confirmation).",
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate SEO discovery files and run gated IndexNow notifications."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help="Repository root directory (defaults to parent of scripts/).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate sitemap.xml, sitemap.txt, robots.txt, and public IndexNow key file.",
    )
    parser.add_argument("--before", help="Base git commit ref for dry-run or submit diff.")
    parser.add_argument("--after", help="Target git commit ref for dry-run or submit diff.")
    parser.add_argument(
        "--submit",
        action="store_true",
        help="Submit verified plan to IndexNow (requires --before, --after, and --confirm-published).",
    )
    parser.add_argument(
        "--confirm-published",
        help="Exact full 40-char --after commit SHA confirming publication before --submit.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        has_before = args.before is not None
        has_after = args.after is not None

        if args.confirm_published is not None and not args.submit:
            raise DiscoveryError("--confirm-published requires --submit")
        if has_before != has_after:
            raise DiscoveryError("--before and --after must be provided together")
        if args.check and (has_before or has_after or args.submit):
            raise DiscoveryError("--check cannot be combined with --before/--after/--submit")

        if args.submit:
            if not (has_before and has_after):
                raise DiscoveryError("--submit requires both --before and --after")
            if args.confirm_published is None:
                raise DiscoveryError("--submit requires --confirm-published <FULL_AFTER_SHA>")
            result = submit_plan(
                before=args.before,
                after=args.after,
                confirm_published=args.confirm_published,
                root=args.root,
            )
        elif has_before and has_after:
            result = plan_discovery(before=args.before, after=args.after, root=args.root)
        else:
            result = check_site(root=args.root)

        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (DiscoveryError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"SEO discovery failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
