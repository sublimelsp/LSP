from __future__ import annotations

from .setup import add_config
from .setup import close_test_view
from .setup import expand
from .setup import remove_config
from .setup import SublimeAioTestCase
from LSP.plugin.core.open import open_file
from LSP.plugin.core.registry import windows
from LSP.plugin.core.types import ClientConfig
from LSP.plugin.core.url import filename_to_uri
from LSP.plugin.core.windows import Session
from LSP.plugin.documents import DocumentSyncListener
from os.path import join
from sublime_plugin import find_view_event_listener
from typing import TYPE_CHECKING
from typing_extensions import override
from unittest.mock import MagicMock
from unittest.mock import patch
import asyncio
import sublime

if TYPE_CHECKING:
    from LSP.plugin.core.windows import WindowManager


class QueuedStartTests(SublimeAioTestCase):
    """Starts that wait for the start lock must use the config as it is when they get the lock."""

    @override
    async def setUp(self) -> None:
        self.window = sublime.active_window()
        wm = windows.lookup(self.window)
        assert wm
        self.wm: WindowManager = wm
        filename = expand(join("$packages", "LSP", "tests", "testfile.txt"), self.window)
        await close_test_view(self.window.find_open_file(filename))
        view = await open_file(self.window, filename_to_uri(filename))
        assert view
        self.view = view
        listener = find_view_event_listener(self.view, DocumentSyncListener)
        assert listener
        self.listener = listener
        # The selector doesn't match the view, so that registering the config doesn't start a session for it. The
        # command doesn't exist, so that every start that gets as far as starting the server fails.
        self.config = ClientConfig(
            name="TEST-QUEUED-START",
            command=["lsp-test-nonexistent-language-server"],
            selector="source.lsp-test-queued-start",
            enabled=True,
        )
        add_config(self.config)
        self.assertIsNotNone(self.wm.get_config_manager().get_config(self.config.name))
        message_dialog_patcher = patch("sublime.message_dialog")
        self.message_dialog = message_dialog_patcher.start()
        self.addCleanup(message_dialog_patcher.stop)
        session_patcher = patch("LSP.plugin.core.windows.Session", wraps=Session)
        self.session_class: MagicMock = session_patcher.start()
        self.addCleanup(session_patcher.stop)

    @override
    async def tearDown(self) -> None:
        config_manager = self.wm.get_config_manager()
        config_manager._disabled_for_session.discard(self.config.name)
        if config_manager.get_config(self.config.name):
            remove_config(self.config)
        await close_test_view(self.view)

    def start_lock(self) -> asyncio.Lock:
        if not self.wm._start_lock:
            self.wm._start_lock = asyncio.Lock()
        return self.wm._start_lock

    async def test_failed_start_stops_queued_starts(self) -> None:
        first = asyncio.ensure_future(self.wm.start(self.config, self.listener))
        second = asyncio.ensure_future(self.wm.start(self.config, self.listener))
        self.assertIsNone(await first)
        self.assertIsNone(await second)
        self.assertEqual(self.session_class.call_count, 1)
        self.message_dialog.assert_called_once()
        config = self.wm.get_config_manager().get_config(self.config.name)
        assert config
        self.assertFalse(config.enabled)

    async def test_queued_start_after_config_disabled_for_session(self) -> None:
        async with self.start_lock():
            start = asyncio.ensure_future(self.wm.start(self.config, self.listener))
            await asyncio.sleep(0)
            self.assertTrue(self.wm.is_session_starting())
            self.wm.get_config_manager().disable_config(self.config.name, only_for_session=True)
        self.assertIsNone(await start)
        self.session_class.assert_not_called()
        self.message_dialog.assert_not_called()
        self.assertIsNone(self.wm.get_session(self.config.name))

    async def test_queued_start_after_config_removed(self) -> None:
        async with self.start_lock():
            start = asyncio.ensure_future(self.wm.start(self.config, self.listener))
            await asyncio.sleep(0)
            self.assertTrue(self.wm.is_session_starting())
            remove_config(self.config)
            self.assertIsNone(self.wm.get_config_manager().get_config(self.config.name))
        self.assertIsNone(await start)
        self.session_class.assert_not_called()
        self.message_dialog.assert_not_called()
        self.assertIsNone(self.wm.get_session(self.config.name))
