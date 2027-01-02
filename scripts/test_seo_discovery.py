#!/usr/bin/env python3
"""Unit tests for scripts/seo_discovery.py using temp git fixtures and mocks."""

from __future__ import annotations

from datetime import date
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import seo_discovery  # noqa: E402

HOST = "beiwen-app.github.io"
KEY = seo_discovery.DEFAULT_INDEXNOW_KEY
KEY_FILE = f"{KEY}.txt"
TODAY = date(2026, 12, 28)

SAMPLE_SITEMAP_XML = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://beiwen-app.github.io/</loc><lastmod>2026-12-16</lastmod></url>
  <url><loc>https://beiwen-app.github.io/support.html</loc><lastmod>2026-12-28</lastmod></url>
  <url><loc>https://beiwen-app.github.io/legal/privacy.html</loc></url>
</urlset>
"""

SAMPLE_SITEMAP_TXT = """https://beiwen-app.github.io/
https://beiwen-app.github.io/support.html
https://beiwen-app.github.io/legal/privacy.html
"""

SAMPLE_ROBOTS_TXT = """User-agent: *
Allow: /

Sitemap: https://beiwen-app.github.io/sitemap.xml
Sitemap: https://beiwen-app.github.io/sitemap.txt
"""


def _write_file(root: Path, rel_path: str, content: str) -> Path:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _populate_valid_site(root: Path) -> None:
    _write_file(root, "index.html", "<!doctype html><title>Home</title>\n")
    _write_file(root, "support.html", "<!doctype html><title>Support</title>\n")
    _write_file(root, "legal/privacy.html", "<!doctype html><title>Privacy</title>\n")
    _write_file(root, "noncanonical.html", "<!doctype html><title>Extra</title>\n")
    _write_file(root, "sitemap.xml", SAMPLE_SITEMAP_XML)
    _write_file(root, "sitemap.txt", SAMPLE_SITEMAP_TXT)
    _write_file(root, "robots.txt", SAMPLE_ROBOTS_TXT)
    _write_file(root, KEY_FILE, f"{KEY}\n")


def _git(root: Path, *args: str) -> str:
    env = {
        "GIT_AUTHOR_NAME": "Test Author",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test Committer",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        "HOME": str(root),
    }
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
        shell=False,
        env=env,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


def _init_git_repo(root: Path) -> str:
    _git(root, "init")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "initial")
    return _git(root, "rev-parse", "HEAD")


class TestSeoDiscoveryValidation(unittest.TestCase):
    def test_valid_fixture_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            result = seo_discovery.check_site(root=root, today=TODAY)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["urlCount"], 3)
            self.assertEqual(result["keyFile"], KEY_FILE)

    def test_real_repo_passes(self) -> None:
        result = seo_discovery.check_site(root=seo_discovery.DEFAULT_ROOT, today=date.today())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(
            result["urls"],
            [
                "https://beiwen-app.github.io/",
                "https://beiwen-app.github.io/support.html",
                "https://beiwen-app.github.io/legal/accessibility.html",
                "https://beiwen-app.github.io/legal/privacy.html",
                "https://beiwen-app.github.io/legal/terms.html",
                "https://beiwen-app.github.io/guides/pdf-self-test.html",
            ],
        )

    def test_xml_txt_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            _write_file(
                root,
                "sitemap.txt",
                "https://beiwen-app.github.io/\nhttps://beiwen-app.github.io/legal/privacy.html\n",
            )
            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.check_site(root=root, today=TODAY)

    def test_xml_txt_order_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            _write_file(
                root,
                "sitemap.txt",
                (
                    "https://beiwen-app.github.io/support.html\n"
                    "https://beiwen-app.github.io/\n"
                    "https://beiwen-app.github.io/legal/privacy.html\n"
                ),
            )
            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.check_site(root=root, today=TODAY)

    def test_wrong_xml_namespace_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            _write_file(
                root,
                "sitemap.xml",
                SAMPLE_SITEMAP_XML.replace(seo_discovery.SITEMAP_NS, "http://example.com/bad"),
            )
            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.check_site(root=root, today=TODAY)

    def test_invalid_lastmod_date_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            _write_file(
                root,
                "sitemap.xml",
                SAMPLE_SITEMAP_XML.replace("2026-12-28", "2026-02-30"),
            )
            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.check_site(root=root, today=TODAY)

    def test_future_lastmod_date_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            _write_file(
                root,
                "sitemap.xml",
                SAMPLE_SITEMAP_XML.replace("2026-12-28", "2026-12-29"),
            )
            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.check_site(root=root, today=TODAY)

    def test_foreign_host_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            bad_url = "https://other.example.com/support.html"
            _write_file(
                root,
                "sitemap.xml",
                SAMPLE_SITEMAP_XML.replace("https://beiwen-app.github.io/support.html", bad_url),
            )
            _write_file(
                root,
                "sitemap.txt",
                SAMPLE_SITEMAP_TXT.replace("https://beiwen-app.github.io/support.html", bad_url),
            )
            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.check_site(root=root, today=TODAY)

    def test_query_string_url_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            bad_url = "https://beiwen-app.github.io/support.html?v=1"
            _write_file(
                root,
                "sitemap.xml",
                SAMPLE_SITEMAP_XML.replace("https://beiwen-app.github.io/support.html", bad_url),
            )
            _write_file(
                root,
                "sitemap.txt",
                SAMPLE_SITEMAP_TXT.replace("https://beiwen-app.github.io/support.html", bad_url),
            )
            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.check_site(root=root, today=TODAY)

    def test_fragment_url_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            bad_url = "https://beiwen-app.github.io/support.html#faq"
            _write_file(
                root,
                "sitemap.xml",
                SAMPLE_SITEMAP_XML.replace("https://beiwen-app.github.io/support.html", bad_url),
            )
            _write_file(
                root,
                "sitemap.txt",
                SAMPLE_SITEMAP_TXT.replace("https://beiwen-app.github.io/support.html", bad_url),
            )
            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.check_site(root=root, today=TODAY)

    def test_missing_robots_txt_sitemap_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            _write_file(
                root,
                "robots.txt",
                "User-agent: *\nAllow: /\n\nSitemap: https://beiwen-app.github.io/sitemap.xml\n",
            )
            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.check_site(root=root, today=TODAY)

    def test_wrong_key_content_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            _write_file(root, KEY_FILE, "wrong-key-value\n")
            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.check_site(root=root, today=TODAY)


class TestSeoDiscoveryPlanAndSubmit(unittest.TestCase):
    def test_single_html_change_included_and_noncanonical_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            _write_file(root, "removed.html", "<!doctype html><title>Gone</title>\n")
            before_sha = _init_git_repo(root)

            _write_file(root, "support.html", "<!doctype html><title>Support v2</title>\n")
            _write_file(root, "noncanonical.html", "<!doctype html><title>Extra v2</title>\n")
            _write_file(root, "app.js", "console.log('js only');\n")
            _write_file(
                root,
                "sitemap.xml",
                SAMPLE_SITEMAP_XML.replace("2026-12-16", "2026-12-17"),
            )
            (root / "removed.html").unlink()
            _git(root, "add", "-A")
            _git(root, "commit", "-m", "update support and non-canonical files")
            after_sha = _git(root, "rev-parse", "HEAD")

            with mock.patch("urllib.request.build_opener") as mocked_opener:
                plan = seo_discovery.plan_discovery(
                    before=before_sha,
                    after=after_sha,
                    root=root,
                    today=TODAY,
                )
                mocked_opener.assert_not_called()

            self.assertEqual(plan["status"], "planned")
            self.assertFalse(plan["submitted"])
            self.assertEqual(plan["urlList"], ["https://beiwen-app.github.io/support.html"])
            excluded_paths = {item["path"] for item in plan["excluded"]}  # type: ignore[index]
            self.assertIn("noncanonical.html", excluded_paths)
            self.assertIn("removed.html", excluded_paths)
            self.assertIn("app.js", excluded_paths)
            self.assertIn("sitemap.xml", excluded_paths)

    def test_sitemap_only_change_results_in_zero_urls_and_no_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            before_sha = _init_git_repo(root)

            _write_file(
                root,
                "sitemap.xml",
                SAMPLE_SITEMAP_XML.replace("2026-12-16", "2026-12-17"),
            )
            _git(root, "add", "sitemap.xml")
            _git(root, "commit", "-m", "sitemap only")
            after_sha = _git(root, "rev-parse", "HEAD")

            called = {"get": 0, "post": 0}

            def fake_get(url: str) -> tuple[int, str, bytes]:
                called["get"] += 1
                return 200, url, b""

            def fake_post(url: str, payload: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
                called["post"] += 1
                return 200, b""

            result = seo_discovery.submit_plan(
                before=before_sha,
                after=after_sha,
                confirm_published=after_sha,
                root=root,
                today=TODAY,
                http_get=fake_get,
                http_post=fake_post,
            )
            self.assertEqual(result["status"], "no_changes")
            self.assertFalse(result["submitted"])
            self.assertEqual(called, {"get": 0, "post": 0})

    def test_submit_gate_rejects_missing_or_wrong_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            before_sha = _init_git_repo(root)
            _write_file(root, "support.html", "<!doctype html><title>Support v2</title>\n")
            _git(root, "add", "support.html")
            _git(root, "commit", "-m", "update support")
            after_sha = _git(root, "rev-parse", "HEAD")

            with mock.patch("sys.stderr", new_callable=io.StringIO):
                rc = seo_discovery.main(
                    ["--root", str(root), "--before", before_sha, "--after", after_sha, "--submit"]
                )
            self.assertEqual(rc, 1)

            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.submit_plan(
                    before=before_sha,
                    after=after_sha,
                    confirm_published=after_sha[:12],
                    root=root,
                    today=TODAY,
                )

    def test_submit_mock_http_success_202(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            before_sha = _init_git_repo(root)
            support_bytes = b"<!doctype html><title>Support v2</title>\n"
            (root / "support.html").write_bytes(support_bytes)
            _git(root, "add", "support.html")
            _git(root, "commit", "-m", "update support")
            after_sha = _git(root, "rev-parse", "HEAD")

            key_bytes = (root / KEY_FILE).read_bytes()
            live = {
                f"https://{HOST}/{KEY_FILE}": key_bytes,
                f"https://{HOST}/support.html": support_bytes,
            }
            captured: dict[str, object] = {}

            def fake_get(url: str) -> tuple[int, str, bytes]:
                return 200, url, live[url]

            def fake_post(url: str, payload: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
                captured["url"] = url
                captured["body"] = json.loads(payload.decode("utf-8"))
                captured["headers"] = headers
                return 202, b""

            result = seo_discovery.submit_plan(
                before=before_sha,
                after=after_sha,
                confirm_published=after_sha,
                root=root,
                today=TODAY,
                http_get=fake_get,
                http_post=fake_post,
            )
            self.assertEqual(result["status"], "notification_accepted_not_indexed")
            self.assertTrue(result["submitted"])
            self.assertEqual(result["httpStatus"], 202)
            self.assertEqual(captured["url"], seo_discovery.INDEXNOW_ENDPOINT)
            self.assertEqual(
                captured["body"],
                {
                    "host": HOST,
                    "key": KEY,
                    "keyLocation": f"https://{HOST}/{KEY_FILE}",
                    "urlList": [f"https://{HOST}/support.html"],
                },
            )

    def test_submit_mock_http_failure_fails_closed_without_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_valid_site(root)
            before_sha = _init_git_repo(root)
            support_bytes = b"<!doctype html><title>Support v2</title>\n"
            (root / "support.html").write_bytes(support_bytes)
            _git(root, "add", "support.html")
            _git(root, "commit", "-m", "update support")
            after_sha = _git(root, "rev-parse", "HEAD")

            key_bytes = (root / KEY_FILE).read_bytes()
            live = {
                f"https://{HOST}/{KEY_FILE}": key_bytes,
                f"https://{HOST}/support.html": support_bytes,
            }
            post_attempts = 0

            def fake_get(url: str) -> tuple[int, str, bytes]:
                return 200, url, live[url]

            def fake_post(url: str, payload: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
                nonlocal post_attempts
                post_attempts += 1
                return 422, b"Unprocessable Entity"

            with self.assertRaises(seo_discovery.DiscoveryError):
                seo_discovery.submit_plan(
                    before=before_sha,
                    after=after_sha,
                    confirm_published=after_sha,
                    root=root,
                    today=TODAY,
                    http_get=fake_get,
                    http_post=fake_post,
                )
            self.assertEqual(post_attempts, 1)


if __name__ == "__main__":
    unittest.main()
