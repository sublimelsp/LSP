from __future__ import annotations

from .setup import SublimeAioTestCase
from .test_mocks import TEST_CONFIG
from LSP.plugin import LspPlugin
from LSP.plugin import NextRequest
from LSP.plugin import request_middleware
from LSP.plugin.core.collections import DottedDict
from LSP.plugin.core.protocol import Error
from LSP.plugin.core.protocol import Request
from LSP.plugin.core.sessions import get_initialize_params
from LSP.plugin.core.sessions import Logger
from LSP.plugin.core.sessions import Manager
from LSP.plugin.core.sessions import Session
from LSP.plugin.core.types import ClientConfig
from LSP.plugin.core.workspace import WorkspaceFolder
from LSP.protocol import Diagnostic
from LSP.protocol import DocumentUri
from LSP.protocol import ErrorCodes
from LSP.protocol import FileCreate
from LSP.protocol import FileDelete
from LSP.protocol import FileRename
from LSP.protocol import LogMessageParams
from LSP.protocol import LSPErrorCodes
from LSP.protocol import MessageActionItem
from LSP.protocol import ShowMessageParams
from LSP.protocol import ShowMessageRequestParams
from LSP.protocol import TextDocumentSyncKind
from typing import Any
from typing import Callable
from typing import Generator
from typing import TYPE_CHECKING
from typing_extensions import override
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch
import asyncio
import inspect
import sublime
import unittest
import weakref

if TYPE_CHECKING:
    from LSP.plugin import ClientRequest


class MockManager(Manager):

    def __init__(self, window: sublime.Window) -> None:
        self._window = window
        self.mock_sessions: list[Session] = []

    def window(self) -> sublime.Window:
        return self._window

    def sessions(self, view: sublime.View, capability: str | None = None) -> Generator[Session, None, None]:
        pass

    def get_session(self, config_name: str, file_path: str) -> Session | None:
        pass

    def get_sessions(self) -> Generator[Session, None, None]:
        yield from self.mock_sessions

    def get_project_path(self, file_name: str) -> str | None:
        return None

    def should_ignore_diagnostics(self, uri: DocumentUri, configuration: ClientConfig) -> str | None:
        return None

    async def start(self, configuration: ClientConfig, initiating_view: sublime.View) -> Session | None:
        pass

    async def on_post_exit(self, session: Session, exit_code: int, exception: Exception | None) -> None:
        pass

    def on_diagnostics_updated(self) -> None:
        pass

    async def handle_message_request(
        self, config_name: str, params: ShowMessageRequestParams
    ) -> MessageActionItem | None:
        return None

    def handle_show_message(self, config_name: str, params: ShowMessageParams) -> None:
        pass

    def handle_log_message(self, config_name: str, params: LogMessageParams) -> None:
        ...

    def handle_stderr_log(self, config_name: str, message: str) -> None:
        ...

    def notify_did_create_files(self, created_files: list[FileCreate]) -> None:
        pass

    def notify_did_rename_files(self, renamed_files: list[FileRename]) -> None:
        pass

    def notify_did_delete_files(self, deleted_files: list[FileDelete]) -> None:
        pass


class MockLogger(Logger):

    def stderr_message(self, message: str) -> None:
        pass

    def outgoing_response(self, request_id: Any, params: Any) -> None:
        pass

    def outgoing_error_response(self, request_id: Any, error: Error) -> None:
        pass

    def outgoing_request(self, request_id: int, method: str, params: Any) -> None:
        pass

    def outgoing_notification(self, method: str, params: Any) -> None:
        pass

    def incoming_response(self, request_id: int | str, params: Any, is_error: bool) -> None:
        pass

    def incoming_request(self, request_id: Any, method: str, params: Any) -> None:
        pass

    def incoming_notification(self, method: str, params: Any, unhandled: bool) -> None:
        pass


class MockSessionBuffer:

    def __init__(self, session: Session, mock_uri: str, mock_language_id: str) -> None:
        self.session = session
        self.session_views = weakref.WeakSet()
        self.mock_uri = mock_uri
        self.mock_language_id = mock_language_id

    @property
    def last_synced_version(self) -> int:
        return 0

    def get_uri(self) -> DocumentUri | None:
        return self.mock_uri

    def get_language_id(self) -> str | None:
        return self.mock_language_id

    def register_capability_async(
        self,
        registration_id: str,
        capability_path: str,
        registration_path: str,
        options: dict[str, Any]
    ) -> None:
        pass

    def unregister_capability_async(
        self,
        registration_id: str,
        capability_path: str,
        registration_path: str
    ) -> None:
        pass

    def on_diagnostics_async(self, raw_diagnostics: list[Diagnostic], version: int) -> None:
        pass


class SessionTest(unittest.TestCase):

    def test_experimental_capabilities(self) -> None:
        wf = WorkspaceFolder.from_path("/foo/bar/baz")
        params = get_initialize_params(
            {},
            [wf],
            ClientConfig(name="test", command=[""], selector="", tcp_port=None, experimental_capabilities=None))
        self.assertNotIn("experimental", params["capabilities"])

        params = get_initialize_params(
            {},
            [wf],
            ClientConfig(name="test", command=[""], selector="", tcp_port=None, experimental_capabilities={}))
        self.assertIn("experimental", params["capabilities"])
        self.assertEqual(params["capabilities"]["experimental"], {})

        experimental_capabilities = {
            "foo": 1,
            "bar": True,
            "baz": "abc"
        }
        config = ClientConfig(
            name="test",
            command=[""],
            selector="",
            tcp_port=None,
            experimental_capabilities=experimental_capabilities
        )
        params = get_initialize_params({}, [wf], config)
        self.assertIn("experimental", params["capabilities"])
        self.assertEqual(params["capabilities"]["experimental"], experimental_capabilities)

    def test_initialize_params(self) -> None:
        wf = WorkspaceFolder.from_path("/foo/bar/baz")
        params = get_initialize_params(
            {}, [wf], ClientConfig(name="test", command=[""], selector="", tcp_port=None,
                                   initialization_options=DottedDict()))
        self.assertIn("initializationOptions", params)
        self.assertEqual(params["initializationOptions"], {})
        params = get_initialize_params(
            {}, [wf], ClientConfig(
                name="test", command=[""], selector="", tcp_port=None,
                initialization_options=DottedDict({"foo": "bar"})))
        self.assertIn("initializationOptions", params)
        self.assertEqual(params["initializationOptions"], {"foo": "bar"})

    def test_document_sync_capabilities(self) -> None:
        manager = MockManager(sublime.active_window())
        session = Session(manager=manager, logger=MockLogger(), workspace_folders=[], config=TEST_CONFIG,
                          plugin_class=None)
        session.capabilities.assign({
            'textDocumentSync': {
                "openClose": True,
                "change": TextDocumentSyncKind.Full,
                "save": True}})  # A boolean with value true means "send didSave"
        self.assertTrue(session.should_notify_did_open())
        self.assertTrue(session.should_notify_did_close())
        self.assertEqual(session.text_sync_kind(), TextDocumentSyncKind.Full)
        self.assertFalse(session.should_notify_will_save())
        self.assertEqual(session.should_notify_did_save(), (True, False))

        session.capabilities.assign({
            'textDocumentSync': {
                "didOpen": {},
                "didClose": {},
                "change": TextDocumentSyncKind.Full,
                "save": True}})  # A boolean with value true means "send didSave"
        self.assertTrue(session.should_notify_did_open())
        self.assertTrue(session.should_notify_did_close())
        self.assertEqual(session.text_sync_kind(), TextDocumentSyncKind.Full)
        self.assertFalse(session.should_notify_will_save())
        self.assertEqual(session.should_notify_did_save(), (True, False))

        session.capabilities.assign({
            'textDocumentSync': {
                "openClose": False,
                "change": TextDocumentSyncKind.None_,
                "save": {},  # An empty dict means "send didSave"
                "willSave": True,
                "willSaveWaitUntil": False}})
        self.assertFalse(session.should_notify_did_open())
        self.assertFalse(session.should_notify_did_close())
        self.assertEqual(session.text_sync_kind(), TextDocumentSyncKind.None_)
        self.assertTrue(session.should_notify_will_save())
        self.assertEqual(session.should_notify_did_save(), (True, False))
        # Nested capabilities.
        self.assertTrue(session.has_capability('textDocumentSync.change'))
        self.assertTrue(session.has_capability('textDocumentSync.save'))
        self.assertTrue(session.has_capability('textDocumentSync.willSave'))
        self.assertFalse(session.has_capability('textDocumentSync.willSaveUntil'))
        self.assertFalse(session.has_capability('textDocumentSync.aintthere'))

        session.capabilities.assign({
            'textDocumentSync': {
                "openClose": False,
                "change": TextDocumentSyncKind.Incremental,
                "save": {"includeText": True},
                "willSave": False,
                "willSaveWaitUntil": True}})
        self.assertFalse(session.should_notify_did_open())
        self.assertFalse(session.should_notify_did_close())
        self.assertEqual(session.text_sync_kind(), TextDocumentSyncKind.Incremental)
        self.assertFalse(session.should_notify_will_save())
        self.assertEqual(session.should_notify_did_save(), (True, True))

        session.capabilities.assign({'textDocumentSync': TextDocumentSyncKind.Incremental})
        self.assertTrue(session.should_notify_did_open())
        self.assertTrue(session.should_notify_did_close())
        self.assertEqual(session.text_sync_kind(), TextDocumentSyncKind.Incremental)
        self.assertFalse(session.should_notify_will_save())  # old-style text sync will never send willSave
        # old-style text sync will always send didSave
        self.assertEqual(session.should_notify_did_save(), (True, False))

        session.capabilities.assign({'textDocumentSync': TextDocumentSyncKind.None_})
        self.assertTrue(session.should_notify_did_open())  # old-style text sync will always send didOpen
        self.assertTrue(session.should_notify_did_close())  # old-style text sync will always send didClose
        self.assertEqual(session.text_sync_kind(), TextDocumentSyncKind.None_)
        self.assertFalse(session.should_notify_will_save())
        self.assertEqual(session.should_notify_did_save(), (True, False))

        session.capabilities.assign({
            'textDocumentSync': {
                "openClose": True,
                "save": False,
                "change": TextDocumentSyncKind.Incremental}})
        self.assertTrue(session.should_notify_did_open())
        self.assertTrue(session.should_notify_did_close())
        self.assertEqual(session.text_sync_kind(), TextDocumentSyncKind.Incremental)
        self.assertFalse(session.should_notify_will_save())
        self.assertEqual(session.should_notify_did_save(), (False, False))

    def test_get_session_buffer_for_uri_with_nonfiles(self) -> None:
        manager = MockManager(sublime.active_window())
        session = Session(manager=manager, logger=MockLogger(), workspace_folders=[], config=TEST_CONFIG,
                          plugin_class=None)
        original = MockSessionBuffer(session, "some-scheme://whatever", "somelang")
        session.register_session_buffer_async(original)
        sb = session.get_session_buffer_for_uri_async("some-scheme://whatever")
        self.assertIsNotNone(sb)
        assert sb
        self.assertEqual(sb.get_language_id(), "somelang")
        self.assertEqual(sb.get_uri(), "some-scheme://whatever")

    def test_get_session_buffer_for_uri_with_files(self) -> None:
        # TODO: write windows-only test
        pass


class SessionExitTest(SublimeAioTestCase):

    async def test_exit_closes_transport_when_sending_fails(self) -> None:
        manager = MockManager(sublime.active_window())
        session = Session(manager=manager, logger=MockLogger(), workspace_folders=[], config=TEST_CONFIG,
                          plugin_class=None)
        transport = AsyncMock()
        transport.send.side_effect = RuntimeError("send failed")
        session._transport = transport
        with self.assertRaises(RuntimeError):
            await session.exit()
        transport.close.assert_awaited_once()
        self.assertIsNone(session._transport)


class SessionProgressTest(SublimeAioTestCase):

    def _create_session(self) -> Session:
        manager = MockManager(sublime.active_window())
        return Session(manager=manager, logger=MockLogger(), workspace_folders=[], config=TEST_CONFIG,
                       plugin_class=None)

    async def test_progress_end_without_begin(self) -> None:
        session = self._create_session()
        await session.on_window_work_done_progress_create({'token': 'token'}, 1)
        session.on_progress({'token': 'token', 'value': {'kind': 'end'}})
        self.assertNotIn('token', session._progress)

    async def test_progress_report_without_begin(self) -> None:
        session = self._create_session()
        await session.on_window_work_done_progress_create({'token': 'token'}, 1)
        session.on_progress({'token': 'token', 'value': {'kind': 'report', 'message': 'working'}})
        self.assertIsNone(session._progress['token'])


class PreSendHookPlugin(LspPlugin):
    """A plugin whose `on_pre_send_request` hook doesn't return until it is released."""

    def __init__(self, weaksession: weakref.ref[Session]) -> None:
        super().__init__(weaksession)
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.error: Exception | None = None

    @override
    async def on_pre_send_request(self, request: ClientRequest, view: sublime.View | None) -> None:
        self.entered.set()
        await self.release.wait()
        if self.error:
            raise self.error


class SessionRequestTest(SublimeAioTestCase):

    def _create_session(self) -> tuple[Session, AsyncMock, MagicMock]:
        manager = MockManager(sublime.active_window())
        session = Session(manager=manager, logger=MockLogger(), workspace_folders=[], config=TEST_CONFIG,
                          plugin_class=None)
        transport = AsyncMock()
        session._transport = transport
        session_view = MagicMock()
        session.register_session_view_async(session_view)
        return session, transport, session_view

    @staticmethod
    async def _wait_for_tasks(session: Session) -> None:
        await asyncio.gather(*session._tasks)

    @staticmethod
    def _sent_methods(transport: AsyncMock) -> list[str]:
        return [call.args[0]["method"] for call in transport.send.await_args_list]

    def _assert_cancelled(self, response: Any) -> None:
        self.assertIsInstance(response, Error)
        assert isinstance(response, Error)
        self.assertEqual(response.code, LSPErrorCodes.RequestCancelled)

    async def test_late_reply_to_cancelled_request(self) -> None:
        session, transport, session_view = self._create_session()
        request = session.request(Request("foo", {}))
        request_id = request.id
        await self._wait_for_tasks(session)
        self.assertEqual(self._sent_methods(transport), ["foo"])
        request.cancel()
        self._assert_cancelled(await request)
        await self._wait_for_tasks(session)
        self.assertEqual(self._sent_methods(transport), ["foo", "$/cancelRequest"])
        session_view.on_request_canceled_async.assert_called_once_with(request_id)
        session_view.on_request_finished_async.assert_not_called()
        # The server may still reply. The reply must be matched to the cancelled request, rather than being reported
        # as a reply with an unknown ID, and it must finish the request in the views.
        with patch("LSP.plugin.core.sessions.print_to_status_bar") as print_to_status_bar:
            await session.on_payload({"jsonrpc": "2.0", "id": request_id, "result": "late"})
        print_to_status_bar.assert_not_called()
        self.assertNotIn(request_id, session._pending_requests)
        session_view.on_request_finished_async.assert_called_once_with(request_id)

    async def test_request_cancelled_before_sending_is_never_sent(self) -> None:
        session, transport, session_view = self._create_session()
        request = session.request(Request("foo", {}))
        request_id = request.id
        request.cancel()
        self._assert_cancelled(await request)
        await self._wait_for_tasks(session)
        transport.send.assert_not_awaited()
        self.assertNotIn(request_id, session._pending_requests)
        session_view.on_request_canceled_async.assert_called_once_with(request_id)
        session_view.on_request_finished_async.assert_called_once_with(request_id)

    async def test_request_cancelled_during_pre_send_hook_is_never_sent(self) -> None:
        session, transport, session_view = self._create_session()
        plugin = PreSendHookPlugin(weakref.ref(session))
        session._plugin = plugin
        request = session.request(Request("foo", {}))
        request_id = request.id
        await plugin.entered.wait()
        request.cancel()
        self._assert_cancelled(await request)
        plugin.release.set()
        await self._wait_for_tasks(session)
        transport.send.assert_not_awaited()
        self.assertNotIn(request_id, session._pending_requests)
        session_view.on_request_canceled_async.assert_called_once_with(request_id)
        session_view.on_request_finished_async.assert_called_once_with(request_id)

    async def test_pre_send_hook_error_after_cancel_is_ignored(self) -> None:
        session, transport, session_view = self._create_session()
        plugin = PreSendHookPlugin(weakref.ref(session))
        plugin.error = RuntimeError("hook failed")
        session._plugin = plugin
        request = session.request(Request("foo", {}))
        request_id = request.id
        await plugin.entered.wait()
        request.cancel()
        self._assert_cancelled(await request)
        with patch("LSP.plugin.core.sessions.exception_log") as exception_log:
            plugin.release.set()
            await self._wait_for_tasks(session)
        exception_log.assert_called_once()
        transport.send.assert_not_awaited()
        self.assertNotIn(request_id, session._pending_requests)
        session_view.on_request_canceled_async.assert_called_once_with(request_id)
        session_view.on_request_finished_async.assert_called_once_with(request_id)

    async def test_transport_close_finishes_pending_requests(self) -> None:
        session, transport, session_view = self._create_session()
        sent = session.request(Request("sent", {}))
        cancelled = session.request(Request("cancelled", {}))
        sent_id = sent.id
        cancelled_id = cancelled.id
        await self._wait_for_tasks(session)
        cancelled.cancel()
        await self._wait_for_tasks(session)
        unsent = session.request(Request("unsent", {}))
        unsent_id = unsent.id
        session_view.on_request_finished_async.assert_not_called()
        await session.on_transport_close(0, None)
        self.assertEqual(session._pending_requests, {})
        for request in (sent, unsent):
            response = await request
            self.assertIsInstance(response, Error)
            assert isinstance(response, Error)
            self.assertEqual(response.code, ErrorCodes.InternalError)
        self._assert_cancelled(await cancelled)
        # Every request finishes exactly once, also the one that was cancelled but whose reply never arrived.
        finished_ids = [call.args[0] for call in session_view.on_request_finished_async.call_args_list]
        self.assertCountEqual(finished_ids, [sent_id, cancelled_id, unsent_id])
        await self._wait_for_tasks(session)
        self.assertEqual(self._sent_methods(transport), ["sent", "cancelled", "$/cancelRequest"])


# The middleware of a test, which may be a plain function.
Middleware = Callable[[Any, NextRequest], Any]


class MiddlewarePlugin(LspPlugin):

    def __init__(self, weaksession: weakref.ref[Session]) -> None:
        super().__init__(weaksession)
        self.middleware: Middleware | None = None

    @request_middleware('custom/request', session='test')
    async def on_custom_request(self, params: Any, view: sublime.View | None, next_: NextRequest) -> Any:
        if self.middleware is None:
            raise AssertionError('the middleware must not be called')
        result = self.middleware(params, next_)
        return await result if inspect.isawaitable(result) else result


class OwnMiddlewarePlugin(MiddlewarePlugin):
    """A plugin with a middleware for the requests of its own session."""

    @request_middleware('custom/request')
    async def on_own_custom_request(self, params: Any, view: sublime.View | None, next_: NextRequest) -> Any:
        return await self.on_custom_request(params, view, next_)


class SessionRequestMiddlewareTest(SublimeAioTestCase):

    def setUp(self) -> None:
        self.manager = MockManager(sublime.active_window())
        self.session = Session(manager=self.manager, logger=MockLogger(), workspace_folders=[], config=TEST_CONFIG,
                               plugin_class=None)
        self.transport = AsyncMock()
        self.session._transport = self.transport
        self.session_view = MagicMock()
        self.session.register_session_view_async(self.session_view)
        self.manager.mock_sessions.append(self.session)

    def add_plugin(self, middleware: Middleware | None, name: str = 'other') -> MiddlewarePlugin:
        config = ClientConfig(name=name, command=[], selector='text.plain', tcp_port=None)
        session = Session(manager=self.manager, logger=MockLogger(), workspace_folders=[], config=config,
                          plugin_class=None)
        plugin = MiddlewarePlugin(weakref.ref(session))
        plugin.middleware = middleware
        session._plugin = plugin
        self.manager.mock_sessions.append(session)
        return plugin

    def set_own_plugin(self, plugin_class: type[MiddlewarePlugin], middleware: Middleware) -> None:
        plugin = plugin_class(weakref.ref(self.session))
        plugin.middleware = middleware
        self.session._plugin = plugin

    def sent_payloads(self) -> list[dict[str, Any]]:
        return [call.args[0] for call in self.transport.send.await_args_list]

    async def settle(self) -> None:
        for _ in range(10):
            await asyncio.sleep(0)

    def assert_finished_once(self, request_id: int) -> None:
        self.session_view.on_request_finished_async.assert_called_once_with(request_id)
        self.assertEqual(self.session._response_handlers, {})

    async def test_other_method(self) -> None:
        self.add_plugin(None)
        request = self.session.request(Request('other/request', {'x': 1}))
        await self.settle()
        self.assertEqual(self.sent_payloads(), [
            {'jsonrpc': '2.0', 'id': request.id, 'method': 'other/request', 'params': {'x': 1}},
        ])
        await self.session.on_payload({'jsonrpc': '2.0', 'id': request.id, 'result': 'done'})
        self.assertEqual(await request, 'done')

    async def test_changes_params_and_result(self) -> None:
        async def middleware(params: Any, next_: NextRequest) -> Any:
            result = await next_({**params, 'x': 2})
            return f'{result}!'

        self.add_plugin(middleware)
        request = self.session.request(Request('custom/request', {'x': 1}))
        await self.settle()
        self.assertEqual(self.sent_payloads(), [
            {'jsonrpc': '2.0', 'id': request.id, 'method': 'custom/request', 'params': {'x': 2}},
        ])
        await self.session.on_payload({'jsonrpc': '2.0', 'id': request.id, 'result': 'done'})
        self.assertEqual(await request, 'done!')
        self.assert_finished_once(request.id)

    async def test_passes_error_response(self) -> None:
        async def middleware(params: Any, next_: NextRequest) -> Any:
            return await next_(params)

        self.add_plugin(middleware)
        request = self.session.request(Request('custom/request', {}))
        await self.settle()
        await self.session.on_payload({'jsonrpc': '2.0', 'id': request.id, 'error': {'code': -32000, 'message': 'x'}})
        result = await request
        assert isinstance(result, Error)
        self.assertEqual(result.code, -32000)

    async def test_answers_without_server(self) -> None:
        def middleware(_params: Any, _next: NextRequest) -> Any:
            return 'local'

        self.add_plugin(middleware)
        request = self.session.request(Request('custom/request', {}))
        self.assertEqual(await request, 'local')
        self.assertEqual(self.sent_payloads(), [])
        self.assert_finished_once(request.id)

    async def test_raised_error(self) -> None:
        def middleware(_params: Any, _next: NextRequest) -> Any:
            raise Error(-32001, 'cannot rename')

        self.add_plugin(middleware)
        request = self.session.request(Request('custom/request', {}))
        result = await request
        assert isinstance(result, Error)
        self.assertEqual((result.code, str(result)), (-32001, 'cannot rename (-32001)'))
        self.assertEqual(self.sent_payloads(), [])
        self.assert_finished_once(request.id)

    async def test_next_called_twice(self) -> None:
        async def middleware(params: Any, next_: NextRequest) -> Any:
            await next_(params)
            return await next_(params)

        self.add_plugin(middleware)
        request = self.session.request(Request('custom/request', {}))
        await self.settle()
        await self.session.on_payload({'jsonrpc': '2.0', 'id': request.id, 'result': 'done'})
        self.assertIsInstance(await request, Error)
        self.assertEqual(len(self.sent_payloads()), 1)

    async def test_chain_order(self) -> None:
        async def first(params: Any, next_: NextRequest) -> Any:
            return ['first', *await next_([*params, 'first'])]

        async def second(params: Any, next_: NextRequest) -> Any:
            return ['second', *await next_([*params, 'second'])]

        self.add_plugin(first, 'first')
        self.add_plugin(second, 'second')
        request = self.session.request(Request('custom/request', []))
        await self.settle()
        self.assertEqual(self.sent_payloads()[0]['params'], ['first', 'second'])
        await self.session.on_payload({'jsonrpc': '2.0', 'id': request.id, 'result': ['server']})
        self.assertEqual(await request, ['first', 'second', 'server'])

    async def test_middleware_of_exiting_session(self) -> None:
        plugin = self.add_plugin(None)
        session = plugin.weaksession()
        assert session
        session._exiting = True
        request = self.session.request(Request('custom/request', {}))
        await self.settle()
        await self.session.on_payload({'jsonrpc': '2.0', 'id': request.id, 'result': 'done'})
        self.assertEqual(await request, 'done')

    async def test_cancel_before_send(self) -> None:
        cancelled = asyncio.Event()

        async def middleware(_params: Any, _next: NextRequest) -> Any:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        self.add_plugin(middleware)
        request = self.session.request(Request('custom/request', {}))
        request_id = request.id
        await self.settle()
        request.cancel()
        result = await request
        assert isinstance(result, Error)
        self.assertEqual(result.code, LSPErrorCodes.RequestCancelled)
        await self.settle()
        self.assertTrue(cancelled.is_set())
        # The server never saw the request, so it gets no `$/cancelRequest` either.
        self.assertEqual(self.sent_payloads(), [])
        self.session_view.on_request_canceled_async.assert_called_once_with(request_id)
        self.assert_finished_once(request_id)

    async def test_cancel_before_middleware_starts(self) -> None:
        self.add_plugin(None)
        request = self.session.request(Request('custom/request', {}))
        request_id = request.id
        request.cancel()
        result = await request
        assert isinstance(result, Error)
        self.assertEqual(result.code, LSPErrorCodes.RequestCancelled)
        await self.settle()
        self.assertEqual(self.sent_payloads(), [])
        self.assert_finished_once(request_id)

    async def test_cancel_after_send(self) -> None:
        async def middleware(params: Any, next_: NextRequest) -> Any:
            return await next_(params)

        self.add_plugin(middleware)
        request = self.session.request(Request('custom/request', {}))
        request_id = request.id
        await self.settle()
        request.cancel()
        result = await request
        assert isinstance(result, Error)
        self.assertEqual(result.code, LSPErrorCodes.RequestCancelled)
        await self.settle()
        self.assertEqual([payload['method'] for payload in self.sent_payloads()],
                         ['custom/request', '$/cancelRequest'])
        self.session_view.on_request_canceled_async.assert_called_once_with(request_id)
        # A late reply finishes the request in the views and doesn't reach the caller.
        await self.session.on_payload({'jsonrpc': '2.0', 'id': request_id, 'result': 'late'})
        self.assert_finished_once(request_id)

    async def test_transport_close_before_send(self) -> None:
        release = asyncio.Event()
        results: list[Any] = []

        async def middleware(params: Any, next_: NextRequest) -> Any:
            await release.wait()
            results.append(await next_(params))
            return 'ignored'

        self.add_plugin(middleware)
        request = self.session.request(Request('custom/request', {}))
        await self.settle()
        await self.session.on_transport_close(0, None)
        result = await request
        assert isinstance(result, Error)
        self.assertEqual(result.code, ErrorCodes.InternalError)
        self.assert_finished_once(request.id)
        release.set()
        await self.settle()
        self.assertIsInstance(results[0], Error)
        self.assertEqual(self.sent_payloads(), [])

    async def test_transport_close_after_send(self) -> None:
        async def middleware(params: Any, next_: NextRequest) -> Any:
            return await next_(params)

        self.add_plugin(middleware)
        request = self.session.request(Request('custom/request', {}))
        await self.settle()
        await self.session.on_transport_close(0, None)
        result = await request
        assert isinstance(result, Error)
        self.assertEqual(result.code, ErrorCodes.InternalError)
        self.assert_finished_once(request.id)

    async def test_own_session(self) -> None:
        async def middleware(params: Any, next_: NextRequest) -> Any:
            return [*await next_([*params, 'own']), 'own']

        self.set_own_plugin(OwnMiddlewarePlugin, middleware)
        request = self.session.request(Request('custom/request', []))
        await self.settle()
        # The session is also in the manager, but its middleware runs once.
        self.assertEqual(self.sent_payloads()[0]['params'], ['own'])
        await self.session.on_payload({'jsonrpc': '2.0', 'id': request.id, 'result': ['server']})
        self.assertEqual(await request, ['server', 'own'])

    async def test_own_session_named(self) -> None:
        async def middleware(params: Any, next_: NextRequest) -> Any:
            return await next_([*params, 'own'])

        self.set_own_plugin(MiddlewarePlugin, middleware)
        self.session.request(Request('custom/request', []))
        await self.settle()
        self.assertEqual(self.sent_payloads()[0]['params'], ['own'])

    async def test_own_session_while_starting(self) -> None:
        def middleware(_params: Any, _next: NextRequest) -> Any:
            return 'own'

        # The manager doesn't have a session before the response to `initialize`.
        self.manager.mock_sessions.remove(self.session)
        self.set_own_plugin(OwnMiddlewarePlugin, middleware)
        self.assertEqual(await self.session.request(Request('custom/request', {})), 'own')

    async def test_own_session_last(self) -> None:
        async def other(params: Any, next_: NextRequest) -> Any:
            return await next_([*params, 'other'])

        async def own(params: Any, next_: NextRequest) -> Any:
            return await next_([*params, 'own'])

        self.set_own_plugin(OwnMiddlewarePlugin, own)
        self.add_plugin(other)
        self.session.request(Request('custom/request', []))
        await self.settle()
        self.assertEqual(self.sent_payloads()[0]['params'], ['other', 'own'])
