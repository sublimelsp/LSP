from __future__ import annotations

from .aio import run_coroutine
from .panels import show_quick_panel
from .settings import userprefs
from .type_converters import position_to_offset
from .views import first_selection_region
from .views import get_uri_and_position_from_location
from .views import MissingUriError
from .views import uri_from_view
from .windows import WindowManager
from .windows import WindowRegistry
from typing import Any
from typing import Callable
from typing import cast
from typing import ClassVar
from typing import Coroutine
from typing import Generator
from typing import Iterable
from typing import TYPE_CHECKING
import inspect
import operator
import sublime
import sublime_api  # pyright: ignore[reportMissingImports]
import sublime_plugin

if TYPE_CHECKING:
    from ...protocol import Diagnostic
    from ...protocol import Location
    from ...protocol import LocationLink
    from .sessions import AbstractViewListener
    from .sessions import Session
    import concurrent.futures

windows = WindowRegistry()


def best_session(view: sublime.View, sessions: Iterable[Session], point: int | None = None) -> Session | None:
    if point is None:
        try:
            point = view.sel()[0].b
        except IndexError:
            return None
    try:
        return max(sessions, key=lambda s: view.score_selector(point, s.config.priority_selector))
    except ValueError:
        return None


def get_position(view: sublime.View, event: dict | None = None, point: int | None = None) -> int | None:
    if isinstance(point, int):
        return point
    if event:
        x, y = event.get("x"), event.get("y")
        if x is not None and y is not None:
            return view.window_to_text((x, y))
    try:
        return view.sel()[0].b
    except IndexError:
        return None


def _is_edit_parameter(param: inspect.Parameter) -> bool:
    """Check whether the given parameter of a `TextCommand.run` method looks like it receives the edit token."""
    if param.kind not in {inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD}:
        return False
    if param.name in {'edit', '_edit', '_'}:
        return True
    annotation = param.annotation
    if isinstance(annotation, str):
        return annotation in {'sublime.Edit', 'Edit'}
    return annotation is sublime.Edit


class AsyncCommandMixin:

    _current_run: concurrent.futures.Future[None] | None = None

    cancel_previous_run: ClassVar[bool] = False
    """Whether to cancel the previous `run` when a new `run` starts."""

    def _on_current_run_done(self, f: concurrent.futures.Future[None]) -> None:
        sublime.set_timeout(lambda: self._clear_current_run(f))

    def _clear_current_run(self, f: concurrent.futures.Future[None]) -> None:
        if self._current_run is f:
            self._current_run = None

    def _run_coro(
        self,
        args: dict[str, Any] | None,
        command: sublime_plugin.Command,
        window: sublime.Window,
        can_accept_input: Callable[[], bool],
    ) -> None:
        run = cast('Callable[..., Coroutine[Any, Any, None]]', command.run)  # pyright: ignore[reportAttributeAccessIssue]
        try:
            # Calling a coroutine function only binds the arguments and does not execute its body yet. So a TypeError
            # raised here can only originate from missing or unexpected arguments.
            coro = run(**args) if args else run()
        except TypeError as e:
            # Matches both "missing N required positional argument(s)" and "missing N required keyword-only
            # argument(s)".
            if 'required' in str(e) and window and can_accept_input():
                window.run_command(
                    'show_overlay', {'overlay': 'command_palette', 'command': command.name(), 'args': args}
                )
                return
            raise
        if self.cancel_previous_run and self._current_run and not self._current_run.done():
            self._current_run.cancel()
        self._current_run = run_coroutine(coro)
        self._current_run.add_done_callback(self._on_current_run_done)


class LspWindowCommand(sublime_plugin.WindowCommand, AsyncCommandMixin):
    """
    Inherit from this class to define requests which are not bound to a particular view. This allows to run requests
    for example from links in HtmlSheets or when an unrelated file has focus.

    A derived class may define its `run` method in one of two ways:

    - As a blocking `def run(self, **kwargs)`. It runs on the main thread, just like a regular
      `sublime_plugin.WindowCommand`.
    - As a coroutine `async def run(self, **kwargs)`. It runs on the asyncio thread. Use this when the command needs to
      await requests to a language server.
    """

    # When this is defined in a derived class, the command is enabled only if there exists a session with the given
    # capability attached to a view in the window.
    capability: str = ''

    # When this is defined in a derived class, the command is enabled only if there exists a session with the given
    # name attached to a view in the window.
    session_name: str = ''

    def __init__(self, window: sublime.Window) -> None:
        super().__init__(window)
        if not self.session_name:
            # Auto-detect session_name based on package name. In case of the LSP package use empty string.
            package_name = self.__module__.split('.')[0]
            if package_name != 'LSP':
                self.session_name = package_name

    def run_(self, edit_token: int, args: dict[str, Any] | None) -> None:
        if not inspect.iscoroutinefunction(self.run):  # pyright: ignore[reportAttributeAccessIssue]
            super().run_(edit_token, args)  # pyright: ignore[reportAttributeAccessIssue]
            return
        args = self.filter_args(args)  # pyright: ignore[reportAttributeAccessIssue]
        self._run_coro(
            args, self, self.window, lambda: sublime_api.window_can_accept_input(self.window.id(), self.name(), args)
        )

    def is_enabled(self) -> bool:
        return self.session() is not None

    def session(self) -> Session | None:
        wm = self.manager()
        if not wm:
            return None
        for session in wm.get_sessions():
            if self.capability and not session.has_capability(self.capability, check_views=True):
                continue
            if self.session_name and session.config.name != self.session_name:
                continue
            return session
        return None

    def sessions(self) -> Generator[Session]:
        wm = self.manager()
        if not wm:
            return
        for session in wm.get_sessions():
            if self.capability and not session.has_capability(self.capability, check_views=True):
                continue
            if self.session_name and session.config.name != self.session_name:
                continue
            yield session

    def session_by_name(self, session_name: str) -> Session | None:
        wm = self.manager()
        if not wm:
            return None
        for session in wm.get_sessions():
            if self.capability and not session.has_capability(self.capability, check_views=True):
                continue
            if session.config.name == session_name:
                return session
        return None

    def manager(self) -> WindowManager | None:
        return windows.lookup(self.window)


class LspTextCommand(sublime_plugin.TextCommand, AsyncCommandMixin):
    """
    Inherit from this class to define your requests that should be triggered via the command palette and/or a
    keybinding.

    A derived class may define its `run` method in one of two ways:

    - As a blocking `def run(self, edit, **kwargs)`. It runs on the main thread and receives an edit token, just like
      a regular `sublime_plugin.TextCommand`. Use this when the command needs to modify the buffer directly.
    - As a coroutine `async def run(self, **kwargs)`. It runs on the asyncio thread and does not receive an edit
      token, because the token would no longer be valid by the time the coroutine runs. Use this when the command
      needs to await requests to a language server.
    """

    # When this is defined in a derived class, the command is enabled only if there exists a session with the given
    # capability attached to the active view.
    capability: str = ''

    # When this is defined in a derived class, the command is enabled only if there exists a session with the given
    # name attached to the active view. By default it will default to the name of the pacakge it's defined in.
    session_name: str = ''

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        run = cls.__dict__.get('run')
        if run is not None and inspect.iscoroutinefunction(run):
            params = list(inspect.signature(run).parameters.values())
            if len(params) > 1 and _is_edit_parameter(params[1]):
                raise TypeError(f"{cls.__name__}.run is a coroutine function and must not take an edit token")

    def __init__(self, view: sublime.View) -> None:
        super().__init__(view)
        if not self.session_name:
            # Auto-detect session_name based on package name. In case of the LSP package use empty string.
            package_name = self.__module__.split('.')[0]
            if package_name != 'LSP':
                self.session_name = package_name

    def run_(self, edit_token: int, args: dict[str, Any] | None) -> None:
        if not inspect.iscoroutinefunction(self.run):  # pyright: ignore[reportAttributeAccessIssue]
            super().run_(edit_token, args)  # pyright: ignore[reportAttributeAccessIssue]
            return
        args = self.filter_args(args)  # pyright: ignore[reportAttributeAccessIssue]
        if window := self.view.window():
            self._run_coro(
                args, self, window, lambda: sublime_api.view_can_accept_input(self.view.id(), self.name(), args)
            )

    def is_enabled(self, event: dict | None = None, point: int | None = None) -> bool:
        if self.capability:
            # At least one active session with the given capability must exist.
            position = get_position(self.view, event, point)
            if position is None:
                return False
            if not self.best_session(self.capability, position):
                return False
        if self.session_name:
            # There must exist an active session with the given (config) name.
            if not self.session_by_name(self.session_name):
                return False
        if not self.capability and not self.session_name:
            # Any session will do.
            return any(self.sessions())
        return True

    def want_event(self) -> bool:
        return True

    @staticmethod
    def applies_to_context_menu(event: dict | None) -> bool:
        return event is not None and 'x' in event

    def get_listener(self) -> AbstractViewListener | None:
        return windows.listener_for_view(self.view)

    def best_session(self, capability: str, point: int | None = None) -> Session | None:
        listener = self.get_listener()
        return listener.session_async(capability, point) if listener else None

    def session_by_name(self, name: str | None = None, capability_path: str | None = None) -> Session | None:
        target = name or self.session_name
        if listener := self.get_listener():
            for sv in listener.session_views_async():
                if sv.session.config.name == target:
                    if capability_path is None or sv.has_capability_async(capability_path):
                        return sv.session
                    return None
        return None

    def sessions(self, capability_path: str | None = None) -> Generator[Session, None, None]:
        if listener := self.get_listener():
            for sv in listener.session_views_async():
                if capability_path is None or sv.has_capability_async(capability_path):
                    yield sv.session


class LspOpenLocationCommand(LspWindowCommand):
    """A command to be used by third-party ST packages that need to open an URI with some abstract scheme."""

    async def run(
        self,
        location: Location | LocationLink,
        session_name: str | None = None,
        flags: sublime.NewFileFlags = sublime.NewFileFlags.NONE,
        group: int = -1,
        event: dict | None = None
    ) -> None:
        if event:
            if modifier_keys := event.get('modifier_keys'):
                if 'primary' in modifier_keys:
                    flags |= sublime.NewFileFlags.ADD_TO_SELECTION | sublime.NewFileFlags.SEMI_TRANSIENT | sublime.NewFileFlags.CLEAR_TO_RIGHT  # ruff: ignore[line-too-long]
                elif 'shift' in modifier_keys:
                    flags |= sublime.NewFileFlags.ADD_TO_SELECTION | sublime.NewFileFlags.SEMI_TRANSIENT
        if session := self.session_by_name(session_name) if session_name else self.session():
            if not await session.open_location(location, flags, group):
                uri, _ = get_uri_and_position_from_location(location)
                message = f"Failed to open {uri}"
                sublime.status_message(message)

    def want_event(self) -> bool:
        return True


class LspRestartServerCommand(LspTextCommand):

    async def run(self, config_name: str | None = None) -> None:
        wm = windows.lookup(self.view.window())
        if not wm:
            return
        config_names = [session.config.name for session in self.sessions()] if not config_name else [config_name]
        if not config_names:
            return
        if len(config_names) == 1:
            index = 0
        elif window := self.view.window():
            index = await show_quick_panel(window, config_names)
        else:
            index = -1
        if index != -1:
            await wm.restart_sessions([config_names[index]])

    def want_event(self) -> bool:
        return False


class LspCheckApplicableCommand(LspTextCommand):

    async def run(self, session_name: str) -> None:
        if wm := windows.lookup(self.view.window()):
            await wm.recheck_is_applicable(self.view, session_name)

    def is_enabled(self, event: dict | None = None, point: int | None = None) -> bool:
        return True

    def want_event(self) -> bool:
        return False


def navigate_diagnostics(
    view: sublime.View, point: int | None, severity_level: int | None, *, forward: bool = True
) -> None:
    try:
        uri = uri_from_view(view)
    except MissingUriError:
        return
    wm = windows.lookup(view.window())
    if not wm:
        return
    if severity_level is None:
        severity_level = userprefs().show_diagnostics_severity_level
    diagnostics: list[Diagnostic] = []
    for session in wm.get_sessions():
        diagnostics.extend(session.diagnostics.get_diagnostics_for_uri(uri, severity_level))
    if not diagnostics:
        return
    # Sort diagnostics by location
    diagnostics.sort(key=lambda d: operator.itemgetter('line', 'character')(d['range']['start']), reverse=not forward)
    if point is None:
        region = first_selection_region(view)
        point = region.b if region is not None else 0
    # Find next/previous diagnostic or wrap around and jump to the first/last one, if there are no more diagnostics in
    # this view after/before the cursor
    op_func = operator.gt if forward else operator.lt
    for diagnostic in diagnostics:
        diag_pos = position_to_offset(view, diagnostic['range']['start'])
        if op_func(diag_pos, point):
            break
    else:
        diag_pos = position_to_offset(view, diagnostics[0]['range']['start'])
    view.run_command('lsp_selection_set', {'regions': [(diag_pos, diag_pos)]})
    view.show_at_center(diag_pos)
    # We need a small delay before showing the popup to wait for the scrolling animation to finish. Otherwise ST would
    # immediately hide the popup.
    sublime.set_timeout(lambda: _show_diagnostic_popup(view, diag_pos), 250)


def _show_diagnostic_popup(view: sublime.View, point: int) -> None:
    view.hide_popup()
    view.run_command('lsp_hover', {'only_diagnostics': True, 'point': point})


class LspNextDiagnosticCommand(LspTextCommand):

    def run(self, edit: sublime.Edit, point: int | None = None, severity_level: int | None = None) -> None:
        navigate_diagnostics(self.view, point, severity_level, forward=True)

    def want_event(self) -> bool:
        return False


class LspPrevDiagnosticCommand(LspTextCommand):

    def run(self, edit: sublime.Edit, point: int | None = None, severity_level: int | None = None) -> None:
        navigate_diagnostics(self.view, point, severity_level, forward=False)

    def want_event(self) -> bool:
        return False
