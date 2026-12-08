from __future__ import annotations

from ...protocol import Diagnostic
from ...protocol import DocumentUri
from ...protocol import FileCreate
from ...protocol import FileDelete
from ...protocol import FileRename
from ...protocol import LogMessageParams
from ...protocol import MessageActionItem
from ...protocol import MessageType
from ...protocol import ShowMessageParams
from ...protocol import ShowMessageRequestParams
from ..api import AbstractPlugin
from ..api import get_plugin
from ..api import IsApplicableContext
from ..api import LspPlugin
from ..api import OnPreStartContext
from ..api import PluginStartError
from .aio import gather_and_flatten_exceptions
from .aio import run_coroutine
from .aio import run_on_asyncio_thread
from .aio import run_on_threadpool
from .configurations import RETRY_COUNT_TIMEDELTA
from .configurations import RETRY_MAX_COUNT
from .configurations import WindowConfigChangeListener
from .configurations import WindowConfigManager
from .constants import MESSAGE_TYPE_LEVELS
from .logging import debug
from .logging import exception_log
from .logging import exceptions_log
from .messages_panel import MessagesPanel
from .panels import LOG_LINES_LIMIT_SETTING_NAME
from .panels import MAX_LOG_LINES_LIMIT_OFF
from .panels import MAX_LOG_LINES_LIMIT_ON
from .panels import PanelManager
from .panels import PanelName
from .protocol import Error
from .protocol import Notification
from .protocol import Point
from .sessions import AbstractViewListener
from .sessions import Logger
from .sessions import Manager
from .sessions import Session
from .settings import client_configs
from .settings import LspSettingsChangeListener
from .settings import userprefs
from .types import ClientConfig
from .types import match_file_operation_filters
from .types import matches_pattern
from .types import sublime_pattern_to_glob
from .types import ViewStatusHandler
from .url import parse_uri
from .views import diagnostic_severity
from .views import extract_variables
from .views import format_diagnostic_for_panel
from .views import make_link
from .workspace import ProjectFolders
from .workspace import sorted_workspace_folders
from .workspace import WorkspaceFolder
from datetime import datetime
from http import HTTPStatus
from subprocess import CalledProcessError
from time import perf_counter
from typing import Any
from typing import cast
from typing import Generator
from typing import TYPE_CHECKING
from typing_extensions import override
from urllib.parse import parse_qs
from urllib.parse import urlencode
from urllib.parse import urlparse
from weakref import ref
from weakref import WeakSet
import asyncio
import functools
import hmac
import json
import secrets
import sublime
import websockets.asyncio.server  # pyright: ignore[reportMissingImports]
import websockets.http11  # pyright: ignore[reportMissingImports]

if TYPE_CHECKING:
    from .tree_view import TreeViewSheet


_NO_DIAGNOSTICS_PLACEHOLDER = "  No diagnostics. Well done!"


def set_diagnostics_count(view: sublime.View, errors: int, warnings: int) -> None:
    try:
        key = AbstractViewListener.TOTAL_ERRORS_AND_WARNINGS_STATUS_KEY
        if userprefs().show_diagnostics_count_in_view_status:
            view.set_status(key, f"E: {errors}, W: {warnings}")
        else:
            view.erase_status(key)
    except Exception:
        pass


class WindowManager(Manager, WindowConfigChangeListener, ViewStatusHandler):

    def __init__(self, window: sublime.Window, workspace: ProjectFolders, config_manager: WindowConfigManager) -> None:
        self._window = window
        self._config_manager = config_manager
        self._start_lock: asyncio.Lock | None = None
        self._starting_count = 0
        self._sessions: set[Session] = set()
        self._workspace = workspace
        self._listeners: WeakSet[AbstractViewListener] = WeakSet()
        self._panel_code_phantoms: sublime.PhantomSet | None = None
        self._server_log: list[tuple[str, str]] = []
        self.panel_manager: PanelManager | None = PanelManager(self._window)
        self.messages_panel: MessagesPanel | None = MessagesPanel(self._window, self.panel_manager)
        self.tree_view_sheets: dict[str, TreeViewSheet] = {}
        self.formatters: dict[str, str] = {}
        self.suppress_sessions_restart_on_project_update = False
        self.total_error_count = 0
        self.total_warning_count = 0
        sublime.set_timeout(functools.partial(self._update_panel_main_thread, _NO_DIAGNOSTICS_PLACEHOLDER, []))
        self.panel_manager.ensure_log_panel()
        self._view_statuses: dict[int, dict[str, str]] = {}  # Mapping(ViewId -> Mapping(ConfigName -> StatusText))
        self._config_manager.add_change_listener(self)

    @property
    @override
    def window(self) -> sublime.Window:
        return self._window

    @property
    def workspace_folders(self) -> list[WorkspaceFolder]:
        return self._workspace.get_workspace_folders()

    def get_and_clear_server_log(self) -> list[tuple[str, str]]:
        log = self._server_log
        self._server_log = []
        return log

    def get_config_manager(self) -> WindowConfigManager:
        return self._config_manager

    def get_sessions(self) -> Generator[Session, None, None]:
        yield from self._sessions

    def is_session_starting(self) -> bool:
        """
        Whether a session is being started in this window, which includes installing the server and waiting for the
        response to the initialize request. Such a session is not returned by `get_sessions` yet.
        """
        return self._starting_count > 0

    def on_load_project_async(self) -> None:
        self.update_workspace_folders_async()
        self._config_manager.update()

    def on_post_save_project_async(self) -> None:
        if self.suppress_sessions_restart_on_project_update:
            self.suppress_sessions_restart_on_project_update = False
            return
        self.on_load_project_async()

    def update_workspace_folders_async(self) -> None:
        if self._workspace.update():
            workspace_folders = self._workspace.get_workspace_folders()
            for session in self._sessions:
                session.update_folders(workspace_folders)

    def enable_config_async(self, config_name: str) -> None:
        self._config_manager.enable_config(config_name)

    def disable_config_async(self, config_name: str) -> None:
        self._config_manager.disable_config(config_name)

    def register_listener_async(self, listener: AbstractViewListener) -> None:
        set_diagnostics_count(listener.view, self.total_error_count, self.total_warning_count)
        # Update workspace folders in case the user have changed those since window was created.
        # There is no currently no notification in ST that would notify about folder changes.
        self.update_workspace_folders_async()
        workspace_folders = self._workspace.get_workspace_folders()
        self._listeners.add(listener)
        for config in self._config_manager.match_view(listener.view, workspace_folders):
            if plugin := get_plugin(config.name):
                if issubclass(plugin, LspPlugin):
                    context = IsApplicableContext(config, listener.view, workspace_folders)
                    if plugin.is_applicable_async(context):
                        run_coroutine(self.start(config, listener))
                elif plugin.is_applicable(listener.view, config):
                    run_coroutine(self.start(config, listener))
            else:
                run_coroutine(self.start(config, listener))

    def unregister_listener_async(self, listener: AbstractViewListener) -> None:
        self._listeners.discard(listener)

    def listeners(self) -> Generator[AbstractViewListener, None, None]:
        yield from self._listeners

    def listener_for_view(self, view: sublime.View) -> AbstractViewListener | None:
        for listener in self.listeners():
            if listener.view == view:
                return listener
        return None

    async def recheck_is_applicable(self, view: sublime.View, config_name: str) -> None:
        if not (listener := self.listener_for_view(view)):
            debug(f'No listener for view {view}')
            return
        scheme = parse_uri(listener.get_uri())[0]
        if (config := self._config_manager.get_config(config_name)) and config.enabled:
            is_applicable = config.match_view(view, scheme, self.window, self.workspace_folders)
            if session := self.get_session(config.name, view.file_name()):
                session_view = session.session_view_for_view_async(view)
                if is_applicable and not session_view:
                    listener.on_session_initialized_async(session)
                elif not is_applicable and session_view:
                    exceptions_log("Error", await session.shutdown_session_view(session_view))
            elif is_applicable:
                await self.start(config, listener)

    @override
    def get_session(self, config_name: str, file_path: str | None = None) -> Session | None:
        if file_path:
            return self._find_session(config_name, file_path)
        for session in self._sessions:
            if session.config.name == config_name and not session.exiting:
                return session
        return None

    def _find_session(self, config_name: str, file_path: str) -> Session | None:
        inside = self._workspace.contains(file_path)
        for session in self._sessions:
            if session.config.name == config_name and not session.exiting and session.handles_path(file_path, inside):
                return session
        return None

    async def _attach_session(self, listener: AbstractViewListener, session: Session) -> Session | None:
        try:
            listener.on_session_initialized_async(session)
        except Exception as ex:
            exception_log(f"failed to attach {session.config.name} to view", ex)
        if not any(session.session_views_async()):
            self._sessions.discard(session)
            await session.end()
            return None
        return session

    @override
    async def start(self, config: ClientConfig, listener: AbstractViewListener) -> Session | None:
        # Counted from the call on, since a start can wait for the lock while another session is started.
        self._starting_count += 1
        try:
            return await self._start(config, listener)
        finally:
            self._starting_count -= 1

    async def _start(self, config: ClientConfig, listener: AbstractViewListener) -> Session | None:
        if not self._start_lock:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            file_path = listener.view.file_name() or ''
            inside = self._workspace.contains(file_path)
            for session in list(self._sessions):
                if (
                    session.config.name == config.name
                    and not session.exiting
                    and session.handles_path(file_path, inside)
                ):
                    # OK, this session is already initialized for this view.
                    session.config.set_view_status(listener.view, "")
                    return await self._attach_session(listener, session)
            # A start that waited for the lock may hold an outdated config: an earlier start of the same config may
            # have failed and disabled it, or the config may have been changed or removed in the meantime.
            current_config = self._config_manager.get_config(config.name)
            if not current_config or not current_config.enabled:
                return None
            config = ClientConfig.from_config(current_config, {})
            config.set_view_status_handler(self)
            try:
                workspace_folders = sorted_workspace_folders(self._workspace.folders, file_path)
                plugin_class = get_plugin(config.name)
                variables = extract_variables(self._window)
                cwd = workspace_folders[0].path if workspace_folders else None
                context = OnPreStartContext(config, variables, listener.view, cwd, workspace_folders)
                if plugin_class:
                    if issubclass(plugin_class, LspPlugin):
                        config.set_view_status(listener.view, "installing...")
                        await plugin_class.on_pre_start(context)
                        cwd = context.working_directory
                    else:
                        if plugin_class.needs_update_or_installation():
                            config.set_view_status(listener.view, "installing...")
                            # Historically these methods tended to run relatively slow.
                            # We don't want to use Sublime's worker thread for this any longer.
                            # Utilize the default thread pool instead.
                            # https://docs.python.org/3/library/asyncio-dev.html#running-blocking-code
                            await run_on_threadpool(plugin_class.install_or_update)
                        additional_variables = plugin_class.additional_variables()
                        if isinstance(additional_variables, dict):
                            variables.update(additional_variables)
                        cannot_start_reason = plugin_class.can_start(
                            self._window, listener.view, workspace_folders, config)
                        if cannot_start_reason:
                            raise PluginStartError(cannot_start_reason)
                        if new_cwd := plugin_class.on_pre_start(self._window, listener.view, workspace_folders, config):
                            cwd = new_cwd
                status = "starting..." if config.tcp_port is None else "waiting for connection..."
                config.set_view_status(listener.view, status)
                session = Session(self, self._create_logger(config.name), workspace_folders, config, plugin_class)
                transport = await config.create_transport_config().start(
                    config.command, config.env, cwd, variables, session)
                try:
                    if plugin_class and issubclass(plugin_class, AbstractPlugin):
                        plugin_class.on_post_start(self._window, listener.view, workspace_folders, config)
                except:
                    await transport.close()
                    raise
            except PluginStartError as ex:
                config.erase_view_status(listener.view)
                message = f"cannot start {config.name}: {ex!s}"
                self._config_manager.disable_config(config.name, only_for_session=True)
                self._window.status_message(message)
                return None
            except Exception as e:
                message = (f'Failed to start {config.name} - disabling for this window for the duration of the current '
                            'session.\nRe-enable by running "LSP: Enable Language Server In Project" from the Command '
                           f'Palette.\n\n--- Error: ---\n{e}')
                exception_log(f"Unable to start language server for {config.name}", e)
                if isinstance(e, CalledProcessError):
                    print("Server output:\n{}".format(e.output.decode('utf-8', 'replace')))
                self._config_manager.disable_config(config.name, only_for_session=True)
                config.erase_view_status(listener.view)
                sublime.message_dialog(message)
                return None
            except asyncio.CancelledError:
                config.erase_view_status(listener.view)
                raise
            try:
                config.set_view_status(listener.view, "initializing...")
                initialize_result = await session.initialize(
                    variables=variables, transport=transport, working_directory=cwd
                )
                if isinstance(initialize_result, Error):
                    raise initialize_result
                self._sessions.add(session)
            except Exception as e:
                message = (
                    f'Failed to initialize {config.name} - disabling for this window for the duration of the current '
                    'session.\nRe-enable by running "LSP: Enable Language Server In Project" from the Command '
                    f'Palette.\n\n--- Error: ---\n{e}'
                )
                exception_log(f"Unable to initialize language server for {config.name}", e)
                if isinstance(e, CalledProcessError):
                    print("Server output:\n{}".format(e.output.decode('utf-8', 'replace')))
                self._config_manager.disable_config(config.name, only_for_session=True)
                sublime.message_dialog(message)
                config.erase_view_status(listener.view)
            except asyncio.CancelledError:
                config.erase_view_status(listener.view)
                raise
            else:
                config.set_view_status(listener.view, "")
                return await self._attach_session(listener, session)
            return None

    def _create_logger(self, config_name: str) -> Logger:
        # The remote logger is always attached since the remote log server can be started on demand at any time. It
        # doesn't do anything while the server is not running.
        router_logger = RouterLogger()
        router_logger.append(RemoteLogger(self, config_name))
        if userprefs().log_server:
            router_logger.append(PanelLogger(self, config_name))
        return router_logger

    @override
    async def handle_message_request(
        self, config_name: str, params: ShowMessageRequestParams
    ) -> MessageActionItem | None:
        if self.messages_panel:
            return await self.messages_panel.add_request(config_name, params)
        return None

    async def restart_sessions(self, config_names: list[str]) -> None:
        await self._end_sessions(config_names)
        listeners = list(self._listeners)
        self._listeners.clear()
        for listener in listeners:
            self.register_listener_async(listener)

    async def _end_sessions(self, config_names: list[str] | None = None) -> None:
        if not self._start_lock:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            coros = []
            for session in list(self._sessions):
                if config_names is None or session.config.name in config_names:
                    debug(f"stopping {session.config.name}")
                    coros.append(session.end())
                    self._sessions.discard(session)
            await asyncio.gather(*coros, return_exceptions=True)

    @override
    def get_project_path(self, file_path: str) -> str | None:
        candidate: str | None = None
        for folder in self._workspace.folders:
            if file_path.startswith(folder):
                if candidate is None or len(folder) > len(candidate):
                    candidate = folder
        return candidate

    @override
    def should_ignore_diagnostics(self, uri: DocumentUri, configuration: ClientConfig) -> str | None:
        scheme, path = parse_uri(uri)
        if scheme != "file":
            return None
        if configuration.diagnostics_mode == "workspace" and not self._workspace.contains(path):
            return "not inside window folders"
        view = self._window.active_view()
        if not view:
            return None
        settings = view.settings()
        if matches_pattern(path, settings.get("binary_file_patterns")):
            return "matches a pattern in binary_file_patterns"
        if matches_pattern(path, settings.get("file_exclude_patterns")):
            return "matches a pattern in file_exclude_patterns"
        patterns = [
            sublime_pattern_to_glob(pattern, is_directory_pattern=True)
            for pattern in cast("list[str]", settings.get("folder_exclude_patterns"))
        ]
        if matches_pattern(path, patterns):
            return "matches a pattern in folder_exclude_patterns"
        if self._workspace.includes_excluded_path(path):
            return "matches a project's folder_exclude_patterns"
        return None

    @override
    async def on_post_exit(self, session: Session, exit_code: int, exception: Exception | None) -> None:
        debug(f"{session.config.name} has stopped")
        self._sessions.discard(session)
        exceptions_log(
            "Error shutting down listeners",
            await gather_and_flatten_exceptions(
                *(listener.on_session_shutdown(session) for listener in self._listeners)
            ),
        )
        # After `Session.end()` the server was asked to stop, so a kill or an error exit code is not a crash.
        if not session.end_requested and (exit_code != 0 or exception):
            config = session.config
            restart = self._config_manager.record_crash(config.name, exit_code, exception)
            if not restart:
                msg = (
                    f'The {config.name} server has crashed {RETRY_MAX_COUNT} times in the last '
                    f'{int(RETRY_COUNT_TIMEDELTA.total_seconds())} seconds.\n\nYou can try to Restart it or you can '
                    'choose Cancel to disable it for this window for the duration of the current session. '
                    'Re-enable by running "LSP: Enable Language Server In Project" from the Command Palette.'
                )
                if exception:
                    msg += f"\n\n--- Error: ---\n{exception}"
                restart = sublime.ok_cancel_dialog(msg, "Restart")
            if restart:
                for listener in self._listeners:
                    self.register_listener_async(listener)
            else:
                self._config_manager.disable_config(config.name, only_for_session=True)

    async def destroy(self) -> None:
        """Destroy everything related to this instance."""
        await self._end_sessions()
        if self.messages_panel:
            self.messages_panel.destroy()
            self.messages_panel = None
        if self.panel_manager:
            self.panel_manager.destroy_output_panels()
            self.panel_manager = None

    @override
    def handle_log_message(self, config_name: str, params: LogMessageParams) -> None:
        if not userprefs().log_debug:
            return
        message_type = params['type']
        level = MESSAGE_TYPE_LEVELS[message_type]
        message = params['message']
        print(f"{config_name}: {level}: {message}")
        if message_type == MessageType.Error:
            self.window.status_message(f"{config_name}: {message}")

    @override
    def handle_stderr_log(self, config_name: str, message: str) -> None:
        self.handle_server_message_async(config_name, message)

    def handle_server_message_async(self, config_name: str, message: str) -> None:
        sublime.set_timeout(lambda: self.log_server_message(config_name, message))

    def log_server_message(self, config_name: str, message: str) -> None:
        self._server_log.append((config_name, message))
        list_len = len(self._server_log)
        max_lines = self.get_log_lines_limit()
        if list_len >= max_lines:
            # Trim leading items in the list, leaving only the max allowed count.
            del self._server_log[:list_len - max_lines]
        if self.panel_manager:
            self.panel_manager.update_log_panel()

    def get_log_lines_limit(self) -> int:
        return MAX_LOG_LINES_LIMIT_ON if self.is_log_lines_limit_enabled() else MAX_LOG_LINES_LIMIT_OFF

    def is_log_lines_limit_enabled(self) -> bool:
        panel = self.panel_manager and self.panel_manager.get_panel(PanelName.Log)
        return bool(panel and panel.settings().get(LOG_LINES_LIMIT_SETTING_NAME, True))

    @override
    def handle_show_message(self, config_name: str, params: ShowMessageParams) -> None:
        level = MESSAGE_TYPE_LEVELS.get(params['type'], "INFO")
        message = params['message']
        msg = f"{config_name}: {level}: {message}"
        debug(msg)
        show_panel = params['type'] <= userprefs().show_messages_panel_level
        if self.messages_panel:
            self.messages_panel.add_message(config_name, params, show_panel)
        if not show_panel:
            self.window.status_message(msg)

    @override
    def on_diagnostics_updated(self) -> None:
        self.total_error_count = 0
        self.total_warning_count = 0
        for session in self._sessions:
            local_errors, local_warnings = session.diagnostics.total_errors_and_warnings()
            self.total_error_count += local_errors
            self.total_warning_count += local_warnings
        for listener in list(self._listeners):
            set_diagnostics_count(listener.view, self.total_error_count, self.total_warning_count)
        if self.panel_manager and self.panel_manager.is_panel_open(PanelName.Diagnostics):
            self.update_diagnostics_panel_async()

    def update_diagnostics_panel_async(self) -> None:
        to_render: list[str] = []
        prephantoms: list[tuple[int, int, str, str]] = []
        row = 0
        max_severity = userprefs().diagnostics_panel_include_severity_level
        contributions: dict[DocumentUri, list[Diagnostic]] = {}
        for session in self._sessions:
            for uri, diagnostics in session.diagnostics.get_diagnostics(max_severity).items():
                contributions.setdefault(uri, []).extend(diagnostics)
        for uri, diagnostics in contributions.items():
            if not diagnostics:
                continue
            _, path = parse_uri(uri)
            to_render.append(f"{path}:")
            row += 1
            for diagnostic in sorted(
                    diagnostics, key=lambda d: (Point.from_lsp(d['range']['start']), diagnostic_severity(d))):
                content, offset, code, href = format_diagnostic_for_panel(diagnostic)
                to_render.append(content)
                if offset is not None and code is not None and href is not None:
                    prephantoms.append((row, offset, code, href))
                row += content.count("\n") + 1
            to_render.append("")  # add spacing between filenames
            row += 1
        characters = "\n".join(to_render)
        if not characters:
            characters = _NO_DIAGNOSTICS_PLACEHOLDER
        sublime.set_timeout(functools.partial(self._update_panel_main_thread, characters, prephantoms))

    def _update_panel_main_thread(self, characters: str, prephantoms: list[tuple[int, int, str, str]]) -> None:
        panel = self.panel_manager and self.panel_manager.ensure_diagnostics_panel()
        if not panel or not panel.is_valid():
            return
        panel.run_command("lsp_update_panel", {"characters": characters})
        if self._panel_code_phantoms is None:
            self._panel_code_phantoms = sublime.PhantomSet(panel, "hrefs")
        phantoms: list[sublime.Phantom] = []
        for row, col, code, href in prephantoms:
            point = panel.text_point(row, col)
            region = sublime.Region(point, point)
            phantoms.append(sublime.Phantom(region, f"({make_link(href, code)})", sublime.PhantomLayout.INLINE))
        self._panel_code_phantoms.update(phantoms)

    def notify_did_create_files(self, created_files: list[FileCreate]) -> None:
        for session in self.get_sessions():
            if filters := session.get_capability('workspace.fileOperations.didCreate.filters', []):
                if files := [
                    file_create for file_create in created_files
                    if match_file_operation_filters(filters, file_create['uri'])
                ]:
                    session.send_notification(Notification.didCreateFiles({'files': files}))

    def notify_did_rename_files(self, renamed_files: list[FileRename]) -> None:
        for session in self.get_sessions():
            if filters := session.get_capability('workspace.fileOperations.didRename.filters', []):
                if files := [
                    file_rename for file_rename in renamed_files
                    if match_file_operation_filters(filters, file_rename['oldUri'])
                ]:
                    session.send_notification(Notification.didRenameFiles({'files': files}))

    def notify_did_delete_files(self, deleted_files: list[FileDelete]) -> None:
        for session in self.get_sessions():
            if filters := session.get_capability('workspace.fileOperations.didDelete.filters', []):
                if files := [
                    file_delete for file_delete in deleted_files
                    if match_file_operation_filters(filters, file_delete['uri'])
                ]:
                    session.send_notification(Notification.didDeleteFiles({'files': files}))

    # --- Implements WindowConfigChangeListener ------------------------------------------------------------------------

    def on_configs_changed(self, configs: list[ClientConfig]) -> None:
        run_coroutine(self.restart_sessions([config.name for config in configs]))

    def on_server_settings_changed(self, configs: list[ClientConfig]) -> None:
        for config in configs:
            if session := self.get_session(config.name):
                session.on_server_settings_changed(config.settings)

    # --- Implements ViewStatusHandler ---------------------------------------------------------------------------------

    @override
    def on_view_status_changed(self, config_name: str, view: sublime.View, status: str | None) -> None:
        view_id = view.id()
        self._view_statuses.setdefault(view_id, {})
        if status is None:
            if config_name in self._view_statuses[view_id]:
                del self._view_statuses[view_id][config_name]
        else:
            self._view_statuses[view_id][config_name] = f"{config_name} ({status})" if status else config_name
        if userprefs().show_view_status:
            statuses = [status.replace('LSP-', '') for status in self._view_statuses[view_id].values()]
            if statuses:
                statuses.sort()
                view_status = f"LSP: {' | '.join(statuses)}"
                view.set_status('lsp-status', view_status)
                return
        view.erase_status('lsp-status')


class WindowRegistry(LspSettingsChangeListener):
    def __init__(self) -> None:
        self._enabled = False
        self._windows: dict[int, WindowManager] = {}
        client_configs.set_listener(self)

    def enable(self) -> None:
        self._enabled = True
        # Initialize manually at plugin_loaded as we'll miss out on "on_new_window_async" events.
        for window in sublime.windows():
            self.lookup(window)

    async def disable(self) -> None:
        self._enabled = False
        await RemoteLogServer.stop()
        await asyncio.gather(*(wm.destroy() for wm in self._windows.values()), return_exceptions=True)
        self._windows = {}

    def lookup(self, window: sublime.Window | None) -> WindowManager | None:
        if not self._enabled or not window or not window.is_valid():
            return None
        if wm := self._windows.get(window.id()):
            return wm
        workspace = ProjectFolders(window)
        window_config_manager = WindowConfigManager(window, client_configs.all)
        manager = WindowManager(window, workspace, window_config_manager)
        self._windows[window.id()] = manager
        return manager

    def listener_for_view(self, view: sublime.View) -> AbstractViewListener | None:
        if manager := self.lookup(view.window()):
            return manager.listener_for_view(view)
        return None

    def discard(self, window: sublime.Window) -> None:
        if wm := self._windows.pop(window.id(), None):
            run_coroutine(wm.destroy())

    # --- Implements LspSettingsChangeListener -------------------------------------------------------------------------

    def on_client_config_updated(self, config_names: set[str] | None = None) -> None:
        for wm in self._windows.values():
            wm.get_config_manager().update(config_names)

    def on_userprefs_updated(self) -> None:
        for wm in self._windows.values():
            wm.on_diagnostics_updated()
            for session in wm.get_sessions():
                run_on_asyncio_thread(session.on_userprefs_changed_async)
            for listener in wm.listeners():
                run_on_asyncio_thread(listener.on_userprefs_changed_async)


class RequestTimeTracker:
    def __init__(self) -> None:
        self._client_initiated_start_times: dict[int | str, float] = {}
        self._server_initiated_start_times: dict[int | str, float] = {}

    def start_tracking(self, request_id: int | str, *, server_initiated: bool) -> None:
        start_times = self._server_initiated_start_times if server_initiated else self._client_initiated_start_times
        start_times[request_id] = perf_counter()

    def end_tracking(self, request_id: int | str, *, server_initiated: bool) -> str:
        duration = '-'
        start_times = self._server_initiated_start_times if server_initiated else self._client_initiated_start_times
        if request_id in start_times:
            start = start_times.pop(request_id)
            duration_ms = perf_counter() - start
            duration = f'{int(duration_ms * 1000)}ms'
        return duration

    @classmethod
    def formatted_now(cls) -> str:
        now = datetime.now()
        return '{}.{:03d}'.format(now.strftime("%H:%M:%S"), int(now.microsecond / 1000))


class PanelLogger(Logger):

    def __init__(self, manager: WindowManager, server_name: str) -> None:
        self._manager = ref(manager)
        self._server_name = server_name
        self._request_time_tracker = RequestTimeTracker()

    def stderr_message(self, message: str) -> None:
        """
        Not handled here as stderr messages are handled by WindowManager regardless
        if this logger is enabled.
        """
        pass

    def log(self, message: str, params: Any) -> None:

        def run_on_async_worker_thread() -> None:
            nonlocal message
            params_str = repr(params)
            if 0 < userprefs().log_max_size <= len(params_str):
                params_str = f'<params with {len(params_str)} characters>'
            message = f"{message}: {params_str}"
            manager = self._manager()
            if manager is not None:
                manager.handle_server_message_async(":", message)

        sublime.set_timeout_async(run_on_async_worker_thread)

    def outgoing_response(self, request_id: int | str, params: Any) -> None:
        if not userprefs().log_server:
            return
        duration = self._request_time_tracker.end_tracking(request_id, server_initiated=True)
        self.log(self._format_response(">>>", request_id, duration), params)

    def outgoing_error_response(self, request_id: int | str, error: Error) -> None:
        if not userprefs().log_server:
            return
        duration = self._request_time_tracker.end_tracking(request_id, server_initiated=True)
        self.log(self._format_response("~~>", request_id, duration), error.to_lsp())

    def outgoing_request(self, request_id: int | str, method: str, params: Any) -> None:
        if not userprefs().log_server:
            return
        self._request_time_tracker.start_tracking(request_id, server_initiated=False)
        self.log(self._format_request("-->", method, request_id), params)

    def outgoing_notification(self, method: str, params: Any) -> None:
        if not userprefs().log_server:
            return
        self.log(self._format_notification(" ->", method), params)

    def incoming_response(self, request_id: int | str, params: Any, is_error: bool) -> None:
        if not userprefs().log_server:
            return
        direction = "<~~" if is_error else "<<<"
        duration = self._request_time_tracker.end_tracking(request_id, server_initiated=False)
        self.log(self._format_response(direction, request_id, duration), params)

    def incoming_request(self, request_id: int | str, method: str, params: Any) -> None:
        if not userprefs().log_server:
            return
        self._request_time_tracker.start_tracking(request_id, server_initiated=True)
        self.log(self._format_request("<--", method, request_id), params)

    def incoming_notification(self, method: str, params: Any, unhandled: bool) -> None:
        if not userprefs().log_server:
            return
        direction = "<? " if unhandled else "<- "
        self.log(self._format_notification(direction, method), params)

    def _format_response(self, direction: str, request_id: int | str, duration: str) -> str:
        time = RequestTimeTracker.formatted_now()
        return f"[{time}] {direction} {self._server_name} ({request_id}) (duration: {duration})"

    def _format_request(self, direction: str, method: str, request_id: int | str) -> str:
        return f"[{RequestTimeTracker.formatted_now()}] {direction} {self._server_name} {method} ({request_id})"

    def _format_notification(self, direction: str, method: str) -> str:
        return f"[{RequestTimeTracker.formatted_now()}] {direction} {self._server_name} {method}"


class RemoteLogServer:
    """
    A websocket server, started on demand, that streams the communication with language servers to a log viewer.

    The server only listens on the loopback interface, on a random free port, and only accepts clients that pass the
    randomly generated token in the `token` query parameter of the connection URL. It stops automatically when there
    are no connected clients for `IDLE_TIMEOUT` seconds.
    """

    IDLE_TIMEOUT = 60

    VIEWER_URL = "https://lsp-log-parser.netlify.app/"
    _server: websockets.asyncio.server.Server | None = None
    _token = ""
    _port = 0
    _clients = 0
    _idle_task: asyncio.Task[None] | None = None

    @classmethod
    def viewer_url(cls) -> str:
        return f"{cls.VIEWER_URL}#{urlencode({'port': cls._port, 'token': cls._token})}"

    @classmethod
    async def start(cls) -> None:
        if cls._server:
            return
        token = secrets.token_urlsafe(32)
        server = await websockets.asyncio.server.serve(
            cls._on_new_client, "127.0.0.1", 0, process_request=functools.partial(cls._authenticate, token)
        )
        cls._server = server
        cls._token = token
        cls._port = server.sockets[0].getsockname()[1]
        cls._clients = 0
        cls._schedule_idle_stop()
        debug(f"Remote log server listening on port {cls._port}")

    @classmethod
    async def stop(cls) -> None:
        cls._cancel_idle_stop()
        if server := cls._server:
            cls._server = None
            cls._token = ""
            cls._port = 0
            server.close()
            await server.wait_closed()
            debug("Remote log server stopped")

    @classmethod
    def broadcast(cls, data: dict[str, Any]) -> None:
        if cls._server and (connections := cls._server.connections):
            json_data = json.dumps(data, sort_keys=True, check_circular=False, separators=(',', ':'))
            websockets.asyncio.server.broadcast(connections, json_data)

    @classmethod
    def _schedule_idle_stop(cls) -> None:
        cls._cancel_idle_stop()
        cls._idle_task = asyncio.create_task(cls._stop_when_idle())

    @classmethod
    def _cancel_idle_stop(cls) -> None:
        if (task := cls._idle_task) and task is not asyncio.current_task():
            task.cancel()
        cls._idle_task = None

    @classmethod
    async def _stop_when_idle(cls) -> None:
        await asyncio.sleep(cls.IDLE_TIMEOUT)
        debug(f"Remote log server had no clients for {cls.IDLE_TIMEOUT} seconds")
        await cls.stop()

    @staticmethod
    def _authenticate(
        token: str, connection: websockets.asyncio.server.ServerConnection, request: websockets.http11.Request
    ) -> websockets.http11.Response | None:
        tokens = parse_qs(urlparse(request.path).query).get("token")
        if tokens and hmac.compare_digest(tokens[0], token):
            return None
        debug(f"Remote log server rejected client {connection.id} with invalid token")
        return connection.respond(HTTPStatus.UNAUTHORIZED, "Invalid token\n")

    @classmethod
    async def _on_new_client(cls, websocket: websockets.asyncio.server.ServerConnection) -> None:
        """Called for every client connecting (after handshake)."""
        server = cls._server
        cls._clients += 1
        cls._cancel_idle_stop()
        try:
            debug(f"New client connected and was given id {websocket.id}")
            async for message in websocket:
                debug(f"Client({websocket.id}) said: {message}")
        finally:
            debug(f"Client({websocket.id}) disconnected")
            # Ignore clients of a server that was stopped in the meantime.
            if server and server is cls._server:
                cls._clients -= 1
                if cls._clients == 0:
                    cls._schedule_idle_stop()


class RemoteLogger(Logger):
    DIRECTION_OUTGOING = 1
    DIRECTION_INCOMING = 2
    _last_id = 0

    def __init__(self, manager: WindowManager, server_name: str) -> None:
        RemoteLogger._last_id += 1
        self._server_name = f'{server_name} ({RemoteLogger._last_id})'

    def stderr_message(self, message: str) -> None:
        self._broadcast_json({
            'server': self._server_name,
            'time': round(perf_counter() * 1000),
            'method': 'stderr',
            'params': message,
            'isError': True,
            'direction': self.DIRECTION_INCOMING,
        })

    def outgoing_request(self, request_id: int | str, method: str, params: Any) -> None:
        self._broadcast_json({
            'server': self._server_name,
            'id': request_id,
            'time': round(perf_counter() * 1000),
            'method': method,
            'params': params,
            'direction': self.DIRECTION_OUTGOING,
        })

    def incoming_response(self, request_id: int | str, params: Any, is_error: bool) -> None:
        self._broadcast_json({
            'server': self._server_name,
            'id': request_id,
            'time': round(perf_counter() * 1000),
            'params': params,
            'direction': self.DIRECTION_INCOMING,
            'isError': is_error,
        })

    def incoming_request(self, request_id: int | str, method: str, params: Any) -> None:
        self._broadcast_json({
            'server': self._server_name,
            'id': request_id,
            'time': round(perf_counter() * 1000),
            'method': method,
            'params': params,
            'direction': self.DIRECTION_INCOMING,
        })

    def outgoing_response(self, request_id: int | str, params: Any) -> None:
        self._broadcast_json({
            'server': self._server_name,
            'id': request_id,
            'time': round(perf_counter() * 1000),
            'params': params,
            'direction': self.DIRECTION_OUTGOING,
        })

    def outgoing_error_response(self, request_id: int | str, error: Error) -> None:
        self._broadcast_json({
            'server': self._server_name,
            'id': request_id,
            'isError': True,
            'params': error.to_lsp(),
            'time': round(perf_counter() * 1000),
            'direction': self.DIRECTION_OUTGOING,
        })

    def outgoing_notification(self, method: str, params: Any) -> None:
        self._broadcast_json({
            'server': self._server_name,
            'time': round(perf_counter() * 1000),
            'method': method,
            'params': params,
            'direction': self.DIRECTION_OUTGOING,
        })

    def incoming_notification(self, method: str, params: Any, unhandled: bool) -> None:
        self._broadcast_json({
            'server': self._server_name,
            'time': round(perf_counter() * 1000),
            'error': 'Unhandled notification!' if unhandled else None,
            'method': method,
            'params': params,
            'direction': self.DIRECTION_INCOMING,
        })

    def _broadcast_json(self, data: dict[str, Any]) -> None:
        RemoteLogServer.broadcast(data)


class RouterLogger(Logger):
    def __init__(self) -> None:
        self._loggers: list[Logger] = []

    def append(self, logger: Logger) -> None:
        self._loggers.append(logger)

    def stderr_message(self, *args: Any, **kwargs: Any) -> None:
        self._foreach("stderr_message", *args, **kwargs)

    def outgoing_response(self, *args: Any, **kwargs: Any) -> None:
        self._foreach("outgoing_response", *args, **kwargs)

    def outgoing_error_response(self, *args: Any, **kwargs: Any) -> None:
        self._foreach("outgoing_error_response", *args, **kwargs)

    def outgoing_request(self, *args: Any, **kwargs: Any) -> None:
        self._foreach("outgoing_request", *args, **kwargs)

    def outgoing_notification(self, *args: Any, **kwargs: Any) -> None:
        self._foreach("outgoing_notification", *args, **kwargs)

    def incoming_response(self, *args: Any, **kwargs: Any) -> None:
        self._foreach("incoming_response", *args, **kwargs)

    def incoming_request(self, *args: Any, **kwargs: Any) -> None:
        self._foreach("incoming_request", *args, **kwargs)

    def incoming_notification(self, *args: Any, **kwargs: Any) -> None:
        self._foreach("incoming_notification", *args, **kwargs)

    def _foreach(self, method: str, *args: Any, **kwargs: Any) -> None:
        for logger in self._loggers:
            getattr(logger, method)(*args, **kwargs)
