import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from cnki_mcp_server import (
    BrowserPool,
    PaperRegistry,
    _clean_article_html,
    _is_cnki_url,
    _online_read_params,
)


class CoreTests(unittest.TestCase):
    def test_cnki_url_allowlist(self):
        self.assertTrue(_is_cnki_url("https://kns.cnki.net/kcms2/article/abstract?v=1"))
        self.assertFalse(_is_cnki_url("http://kns.cnki.net/example"))
        self.assertFalse(_is_cnki_url("https://cnki.net.evil.example/"))

    def test_registry_survives_restart_without_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "registry.json"
            url = "https://kns.cnki.net/kcms2/article/abstract?v=test"
            label = PaperRegistry(path).register(url, "作者", "2026", "标题")
            self.assertTrue(label.startswith("cnki:"))
            self.assertEqual(PaperRegistry(path).resolve(label), url)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("cookie", json.dumps(payload).lower())

    def test_article_html_cleanup(self):
        value = "<h2>第一节</h2><p>正文&nbsp;内容</p><script>ignore()</script>"
        cleaned = _clean_article_html(value)
        self.assertIn("第一节", cleaned)
        self.assertIn("正文 内容", cleaned)
        self.assertNotIn("<p>", cleaned)
        self.assertNotIn("ignore()", cleaned)

    def test_online_reader_params(self):
        params = _online_read_params([
            "https://kns.cnki.net/nzkhtml/read?fileName=A&tableName=CJFD&dbCode=CJFD&invoice=token"
        ])
        self.assertEqual(params["filename"], "A")
        self.assertEqual(params["invoice"], "token")


class BrowserPoolTests(unittest.IsolatedAsyncioTestCase):
    async def test_release_page_closes_context_only_after_last_active_page(self):
        pool = BrowserPool()
        context = MagicMock()
        context.close = AsyncMock()
        pool._context = context
        pool._active_pages = 2
        first_page = MagicMock()
        first_page.close = AsyncMock()
        second_page = MagicMock()
        second_page.close = AsyncMock()

        with patch.object(pool, "_release_profile_lock") as release_lock:
            await pool.release_page(first_page)
            self.assertEqual(pool._active_pages, 1)
            context.close.assert_not_awaited()
            release_lock.assert_not_called()

            await pool.release_page(second_page)
            self.assertEqual(pool._active_pages, 0)
            context.close.assert_awaited_once()
            release_lock.assert_called_once()
            self.assertIsNone(pool._context)

    async def test_create_context_releases_profile_lock_when_launch_fails(self):
        pool = BrowserPool()
        chromium = MagicMock()
        chromium.launch_persistent_context = AsyncMock(
            side_effect=RuntimeError("browser launch failed")
        )
        pool._playwright = MagicMock(chromium=chromium)

        with (
            patch.object(pool, "_acquire_profile_lock", new=AsyncMock()) as acquire_lock,
            patch.object(pool, "_release_profile_lock") as release_lock,
        ):
            with self.assertRaisesRegex(RuntimeError, "browser launch failed"):
                await pool._create_context()

        acquire_lock.assert_awaited_once()
        release_lock.assert_called_once()

    async def test_release_page_still_releases_context_when_page_close_fails(self):
        pool = BrowserPool()
        context = MagicMock()
        context.close = AsyncMock()
        pool._context = context
        pool._active_pages = 1
        page = MagicMock()
        page.close = AsyncMock(side_effect=RuntimeError("page close failed"))

        with patch.object(pool, "_release_profile_lock") as release_lock:
            with self.assertRaisesRegex(RuntimeError, "page close failed"):
                await pool.release_page(page)

        self.assertEqual(pool._active_pages, 0)
        context.close.assert_awaited_once()
        release_lock.assert_called_once()
        self.assertIsNone(pool._context)


if __name__ == "__main__":
    unittest.main()
