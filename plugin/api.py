from __future__ import annotations

from ..protocol import LSPAny
from .core.aio import run_on_threadpool
from .core.constants import ST_STORAGE_PATH
from .core.logging import exception_log
from .core.protocol import Response
from .core.settings import client_configs
from .core.types import method2attr
from .core.url import parse_uri
from .core.views import uri_from_view
from abc import ABC
from abc import abstractmethod
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Any
from typing import Awaitable
from typing import Callable
from typing import Final
from typing import final
from typing import Tuple
from typing import TYPE_CHECKING
from typing import TypeVar
from typing import Union
from typing_extensions import deprecated
import inspect
import sublime

if TYPE_CHECKING:
    from ..protocol import ConfigurationItem
    from ..protocol import DocumentUri
    from ..protocol import ExecuteCommandParams
    from .core.collections import DottedDict
    from .core.constants import MarkdownLangMap
    from .core.protocol import ClientNotification
    from .core.protocol import ClientRequest
    from .core.protocol import ClientResponse
    from .core.protocol import Notification
    from .core.protocol import Request
    from .core.protocol import ServerNotification
    from .core.protocol import ServerRequest
    from .core.protocol import ServerResponse
    from .core.sessions import Session
    from .core.sessions import SessionBufferProtocol
    from .core.sessions import SessionViewProtocol
    from .core.types import ClientConfig
    from .core.workspace import WorkspaceFolder
    from weakref import ref
    import asyncio


HANDLER_MARKER = '__HANDLER_MARKER'
COMMAND_HANDLER_MARKER = '__COMMAND_HANDLER_MARKER'
URI_HANDLER_MARKER = '__URI_HANDLER_MARKER'
CLIENT_REQUEST_MIDDLEWARE_MARKER = '__CLIENT_REQUEST_MIDDLEWARE_MARKER'

# P represents the parameters *after* the 'self' argument
P = TypeVar('P', bound=LSPAny)
R = TypeVar('R', bound=LSPAny)
CommandHandler = Callable[['list[P] | None'], 'Awaitable[R]']
CommandHandlerForDecorator = Callable[[Any, 'list[P] | None'], 'Awaitable[R]']
UriHandler = Callable[['DocumentUri', sublime.NewFileFlags], 'Awaitable[sublime.Sheet | None]']
# Decorator needs a dedicated type with `Any` as the first parameter representing `Self` to make its
# implementation happy. I couldn't find a better way (Concatenate and ParamSpec don't seem to help here).
UriHandlerForDecorator = Callable[[Any, 'DocumentUri', sublime.NewFileFlags], 'Awaitable[sublime.Sheet | None]']
PostResponseCallback = Callable[[], None]
SendRequest = Callable[[Any], 'Awaitable[Any]']
"""
The function that a client request middleware calls to send the request with the given params on: to the next
middleware, or to the server. It returns the result of the request or an `Error`.
"""
ClientRequestMiddleware = Callable[[Any, 'sublime.View | None', SendRequest], 'Awaitable[Any]']
ClientRequestMiddlewareForDecorator = Callable[[Any, Any, 'sublime.View | None', SendRequest], 'Awaitable[Any]']
RequestHandlerResponse = Union[R, Tuple[R, PostResponseCallback]]


g_plugins: dict[str, type[AbstractPlugin | LspPlugin]] = {}


class PluginStartError(Exception):
    """
    Abort startup with a user-visible message.

    Raise it from `on_pre_start_async` to prevent plugin from starting.
    First argument is the text that will be shown in the status field.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)


@deprecated('Use LspPlugin.register() instead')
def register_plugin(plugin: type[AbstractPlugin], notify_listener: bool = True) -> None:
    """
    Register an LSP plugin in LSP.

    You should put a call to this function in your `plugin_loaded` callback. This way, when your package is disabled
    by a user and then re-enabled again by a user, the changes in state are picked up by LSP, and your language server
    will start for the relevant views.

    While your helper package may still work without calling `register_plugin` in `plugin_loaded`, the user will have a
    better experience when you do call this function.

    Your implementation should look something like this:

    ```python
    from LSP.plugin import register_plugin
    from LSP.plugin import unregister_plugin
    from LSP.plugin import AbstractPlugin


    class MyPlugin(AbstractPlugin):
        ...


    def plugin_loaded():
        register_plugin(MyPlugin)

    def plugin_unloaded():
        unregister_plugin(MyPlugin)
    ```

    If you need to install supplementary files (e.g. javascript source code that implements the actual server), do so
    in `AbstractPlugin.install_or_update` in a blocking manner, without the use of Python's `threading` module.
    """
    register_plugin_impl(plugin, notify_listener)


def register_plugin_impl(plugin: type[AbstractPlugin | LspPlugin], notify_listener: bool = True) -> None:
    if notify_listener:
        # There is a bug in Sublime Text's `plugin_loaded` callback. When the package is in the list of
        # `"ignored_packages"` in Packages/User/Preferences.sublime-settings, and then removed from that list, the
        # sublime.Settings object has missing keys/values. To circumvent this, we run the actual registration one tick
        # later. At that point, the settings object is fully loaded. At least, it seems that way. For more context,
        # see https://github.com/sublimehq/sublime_text/issues/3379
        # and https://github.com/sublimehq/sublime_text/issues/2099
        sublime.set_timeout(lambda: _register_plugin_impl(plugin, notify_listener))
    else:
        _register_plugin_impl(plugin, notify_listener)


def _register_plugin_impl(plugin: type[AbstractPlugin | LspPlugin], notify_listener: bool) -> None:
    name = plugin.name() if issubclass(plugin, AbstractPlugin) else plugin.name
    if name in g_plugins:
        return
    try:
        if issubclass(plugin, AbstractPlugin):
            _, settings_path = plugin.configuration()
        else:
            settings_path = f"Packages/{name}/{name}.sublime-settings"
        if client_configs.add_external_config(name, settings_path, notify_listener):
            g_plugins[name] = plugin
    except Exception as ex:
        exception_log(f'Failed to register plugin "{name}"', ex)


@deprecated('Use LspPlugin.unregister() instead')
def unregister_plugin(plugin: type[AbstractPlugin]) -> None:
    """
    Unregister an LSP plugin in LSP.

    You should put a call to this function in your `plugin_unloaded` callback. this way, when your package is disabled
    by a user, your language server is shut down for the views that it is attached to. This results in a good user
    experience.
    """
    unregister_plugin_impl(plugin)


def unregister_plugin_impl(plugin: type[AbstractPlugin | LspPlugin]) -> None:
    name = plugin.name() if issubclass(plugin, AbstractPlugin) else plugin.__module__.split('.')[0]
    try:
        g_plugins.pop(name, None)
        client_configs.remove_external_config(name)
    except Exception as ex:
        exception_log(f'Failed to unregister plugin "{name}"', ex)


def get_plugin(name: str) -> type[AbstractPlugin | LspPlugin] | None:
    return g_plugins.get(name)


class APIHandler:
    """Trigger initialization of decorated API methods."""

    def __init__(self) -> None:
        super().__init__()
        # Map m_* attr names → method names (strings only, no bound methods) to avoid
        # the reference cycle self → bound_method.__self__ → self that prevents GC.
        self.handler_attr_map: dict[str, str] = {}
        self._command_handler_map: dict[str, str] = {}
        self._uri_handler_map: dict[str, str] = {}
        self._client_request_middleware_map: dict[tuple[str | None, str], str] = {}
        for name, value in inspect.getmembers(self, inspect.ismethod):
            if hasattr(value, HANDLER_MARKER):
                self.handler_attr_map[method2attr(getattr(value, HANDLER_MARKER))] = name
            elif hasattr(value, COMMAND_HANDLER_MARKER):
                self._command_handler_map[getattr(value, COMMAND_HANDLER_MARKER)] = name
            elif hasattr(value, URI_HANDLER_MARKER):
                self._uri_handler_map[getattr(value, URI_HANDLER_MARKER)] = name
            elif hasattr(value, CLIENT_REQUEST_MIDDLEWARE_MARKER):
                self._client_request_middleware_map[getattr(value, CLIENT_REQUEST_MIDDLEWARE_MARKER)] = name

    def get_command_handler(self, command_name: str) -> CommandHandler[P, R] | None:
        if handler_name := self._command_handler_map.get(command_name):
            return getattr(self, handler_name)
        return None

    def get_uri_handler(self, scheme: str) -> UriHandler | None:
        if handler_name := self._uri_handler_map.get(scheme):
            return getattr(self, handler_name)
        return None

    def get_client_request_middleware(self, session_name: str | None, method: str) -> ClientRequestMiddleware | None:
        """
        Get the client request middleware for the given session and method.

        :param      session_name:   The name of the session, or `None` for the session that the plugin handles.
        :param      method:         The LSP request method name.
        """
        if handler_name := self._client_request_middleware_map.get((session_name, method)):
            return getattr(self, handler_name)
        return None


def notification_handler(method: str) -> Callable[[Callable[[Any, P], None]], Callable[[Any, P], None]]:
    """
    Decorator to mark a method as a handler for a specific LSP notification.

    Usage:
        ```py
        @notification_handler('eslint/status')
        def on_eslint_status(self, params: str) -> None:
            ...
        ```

    The decorated method will be called with the notification parameters whenever the specified
    notification is received from the language server. Notification handlers do not return a value.

    :param      method:             The LSP notification method name (e.g., 'eslint/status').
    :returns:   A decorator that registers the function as a notification handler.
    """

    def decorator(func: Callable[[Any, P], None]) -> Callable[[Any, P], None]:
        setattr(func, HANDLER_MARKER, method)
        return func

    return decorator


def request_handler(
    method: str
) -> Callable[[Callable[[Any, P], Awaitable[RequestHandlerResponse]]], Callable[[Any, P, int], Awaitable[Response[R]]]]:  # pyright: ignore[reportInvalidTypeVarUse]
    """
    Decorator to mark a coroutine method as a handler for a specific LSP request.

    Usage:
        ```py
        @request_handler('eslint/openDoc')
        async def on_open_doc(self, params: TextDocumentIdentifier) -> bool:
            ...
        ```

    The decorated coroutine method will be called with the request parameters whenever the specified
    request is received from the language server. The coroutine method must return a response value.
    The framework will automatically send it back to the server.

    An older, but backwards-compatible way to define a request handler is by defining a function that returns a Promise.
    While that works, the advice is to define a coroutine function. To send an error response, resolve the Promise
    with an `Error`.

    :param      method:             The LSP request method name (e.g., 'eslint/openDoc').
    :returns:   A decorator that registers the coroutine function as a request handler.
    """

    def decorator(
        func: Callable[[Any, P], Awaitable[RequestHandlerResponse]]
    ) -> Callable[[Any, P, int], Awaitable[Response[R]]]:

        @wraps(func)
        async def wrapper(self: Any, params: P, request_id: int) -> Response[Any]:
            response = await func(self, params)
            if isinstance(response, tuple):
                result, post_request_callback = response
            else:
                result = response
                post_request_callback = None
            return Response(request_id, result, post_request_callback)

        setattr(wrapper, HANDLER_MARKER, method)
        return wrapper

    return decorator


def command_handler(command_name: str) -> Callable[[CommandHandlerForDecorator], CommandHandlerForDecorator]:
    """
    Decorator to mark a method as a handler for a specific server command.

    Intercepts a `workspace/executeCommand` request with the given command name when triggered by the client.
    The decorated method is called with the command's `arguments` list (or `None` if absent).
    The decorated method is called on the asyncio thread, regardless of which thread the command was executed from.

    Usage:
        ```py
        @command_handler('typescript.rename')
        async def on_custom_rename(self, arguments: list[LSPAny] | None) -> LspAny:
            ...
        ```

    Note:
        Instead of `LSPAny`'s you can use more appropriate type for the specific command that is being handled.

    :param      command_name:   The command name as advertised by the server (e.g., 'rust-analyzer.showReferences').
    :returns:   A decorator that registers the function as a command handler.
    """

    def decorator(func: CommandHandlerForDecorator) -> CommandHandlerForDecorator:
        setattr(func, COMMAND_HANDLER_MARKER, command_name)
        return func

    return decorator


def uri_handler(scheme: str) -> Callable[[UriHandlerForDecorator], UriHandlerForDecorator]:
    """
    Decorator to mark a method as a handler for URIs with a specific scheme.

    The decorated async method receives the full URI and a `sublime.NewFileFlags` bitflag and must return an opened
    `sublime.Sheet`, or `None` if the URI could not be opened.

    Usage:
        ```py
        @uri_handler('foo')
        async def on_open_foo_uri(self, uri: DocumentUri, flags: sublime.NewFileFlags) -> sublime.Sheet | None:
            ...
        ```

    :param      scheme:     The URI scheme to handle (e.g. `'foo'` for URIs like `foo://...`).
    :returns:   A decorator that registers the function as a URI handler for the given scheme.
    """

    def decorator(func: UriHandlerForDecorator) -> UriHandlerForDecorator:
        setattr(func, URI_HANDLER_MARKER, scheme)
        return func

    return decorator


def client_request_middleware(
    method: str, *, session: str | None = None
) -> Callable[[ClientRequestMiddlewareForDecorator], ClientRequestMiddlewareForDecorator]:
    """
    Decorator to mark a coroutine method as a middleware for a client request, i.e. a request that LSP sends to a
    server.

    The middleware wraps the processing of the request: it gets the params before the request is sent and returns the
    result that the caller receives. So it can change the params or the result, or answer the request without the
    server. It wraps every client request with the given method to the plugin's own server, including `initialize`,
    whether LSP or a plugin makes it.

    Usage:
        ```py
        @client_request_middleware('textDocument/hover')
        async def on_hover(
            self, params: HoverParams, view: sublime.View | None, send_request: SendRequest
        ) -> Hover | Error | None:
            result = await send_request(params)
            if isinstance(result, Error) or not result:
                return result
            return self.improve_hover(result)
        ```

    The coroutine method is called with the params of the request, the view of the request (if any) and
    `send_request`, which sends the request with the given params on and returns its result, or an `Error`. The method
    must return the result of the request. It can:

    - change the params, for example the document and the position, before it calls `send_request`,
    - return a result of its own without calling `send_request`, in which case the request is never sent to the server,
    - change the result that `send_request` returned,
    - return or raise an `Error`, which the caller receives as the error of the request.

    `send_request` may be called at most once.

    The decorator accepts an optional `session` argument, in which case it wraps the client requests to the server of
    the session with that configuration name in the same window instead, for example to complete the edits of a rename
    of another server. That only works while the plugin's own session is running.

        ```py
        @client_request_middleware('textDocument/rename', session='LSP-tsgo')
        async def on_rename(
            self, params: RenameParams, view: sublime.View | None, send_request: SendRequest
        ) -> WorkspaceEdit | Error | None:
            result = await send_request(params)
            if isinstance(result, Error) or not result:
                return result
            return await self.complete_rename(params, result)
        ```

    When several plugins wrap the same client request, the middlewares of the plugins of other sessions come first, in
    the alphabetical order of the configuration names of their sessions. The middleware of the plugin of the server
    that receives the request comes last, so that it sees the params that are sent to its server. For example, when
    LSP-vue wraps the `textDocument/rename` requests to LSP-tsgo, and LSP-tsgo wraps them too, a rename runs as follows:

    1. LSP creates the params for the request.
    2. The middleware of LSP-vue runs until it calls `send_request`.
    3. The middleware of LSP-tsgo runs until it calls `send_request`.
    4. LSP sends the request to the server of LSP-tsgo and receives the response.
    5. The middleware of LSP-tsgo returns the result.
    6. The middleware of LSP-vue returns the result.
    7. LSP handles the result.

    The deprecated `on_pre_send_request_async` and `on_server_response_async` hooks of the plugin of LSP-tsgo run in
    step 4. A middleware that doesn't call `send_request` skips the steps after it up to its own return.

    When the request is cancelled, the task that runs the middlewares is cancelled as well, together with any request
    that a middleware awaits.

    :param      method:     The LSP request method name (e.g., 'textDocument/rename').
    :param      session:    The configuration name of the session whose server receives the requests (e.g.,
                            'LSP-tsgo'), or `None` for the plugin's own server.
    :returns:   A decorator that registers the coroutine function as a client request middleware.
    """

    def decorator(func: ClientRequestMiddlewareForDecorator) -> ClientRequestMiddlewareForDecorator:
        setattr(func, CLIENT_REQUEST_MIDDLEWARE_MARKER, (session, method))
        return func

    return decorator


@dataclass
class IsApplicableContext:
    """Context passed to `LspPlugin.is_applicable_async`."""

    configuration: ClientConfig
    """The resolved `ClientConfig` for this session."""
    view: sublime.View
    """The view being evaluated for server applicability."""
    workspace_folders: list[WorkspaceFolder]
    """The workspace folders active for this session."""


@dataclass
class OnPreStartContext:
    """Context passed to `LspPlugin.on_pre_start_async`."""

    configuration: ClientConfig
    """The resolved `ClientConfig` for this session. Can be mutated to adjust server settings before startup."""
    variables: dict[str, str]
    """Template variables to be substituted in `command`, `env`, and `initialization_options`.
    Can be mutated to inject or override variables."""
    view: sublime.View
    """The view whose opening or activation triggered the server start."""
    working_directory: str | None
    """The working directory for the server process. Can be mutated to override the default (first workspace folder)."""
    workspace_folders: list[WorkspaceFolder]
    """The workspace folders active for this session."""


@dataclass
class OnTransportReadyContext:
    """Context passed to `LspPlugin.on_transport_ready`."""

    reader: asyncio.StreamReader
    """The transport's stream reader."""
    writer: asyncio.StreamWriter
    """The transport's stream writer."""


class LspPlugin(APIHandler):
    """
    Base class for LSP helper packages.

    Subclass this to integrate a language server with LSP. The session name is automatically
    derived from the top-level package name (i.e. `__module__.split('.')[0]`), so no manual
    configuration is needed.

    A minimal integration looks like this:

    ```py
    from LSP.plugin import LspPlugin


    class LspFooPlugin(LspPlugin):
        pass


    def plugin_loaded() -> None:
        LspFooPlugin.register()


    def plugin_unloaded() -> None:
        LspFooPlugin.unregister()
    ```

    LSP will look for a settings file at `Packages/<package_name>/<package_name>.sublime-settings`
    to read the `command`, `selector`, `schemes`, and other server configuration. Override
    the classmethods below to customise behaviour beyond what the settings file provides.

    Raise `PluginStartError` exception from `on_pre_start_async` to prevent plugin from starting while
    showing relevant message in the status field.

    Use `@notification_handler` and `@request_handler` decorators to handle non-standard
    server-to-client notifications and requests respectively.

    Use `@command_handler` to handle server-specific commands.
    """

    name: Final[str] = ''
    """
    The name of the plugin.

    This is the session name and the key of the settings object (in project settings, for example).
    It is automatically inferred from package name and is not to be changed manually.
    """

    plugin_storage_path: Final[Path] = Path()  # Path is updated on subclassing this class.
    """
    The storage path for the plugin.

    Use this as your directory to install server files. Its path is `$DATA/Package Storage/<Package Name>`.
    """

    @classmethod
    @final
    def register(cls) -> None:
        """
        Register this plugin with LSP.

        Call this from your `plugin_loaded` callback so that LSP picks up configuration changes when your package
        is disabled and re-enabled:

        ```py
        def plugin_loaded() -> None:
            LspFooPlugin.register()
        ```
        """
        register_plugin_impl(cls)

    @classmethod
    @final
    def unregister(cls) -> None:
        """
        Unregister this plugin from LSP.

        Call this from your `plugin_unloaded` callback so that the language server is shut down when your package
        is disabled:

        ```py
        def plugin_unloaded() -> None:
            LspFooPlugin.unregister()
        ```
        """
        unregister_plugin_impl(cls)

    @classmethod
    def is_applicable_async(cls, context: IsApplicableContext) -> bool:
        """
        Determine whether the server should run on the view given by `context.view`.

        The default implementation checks whether the URI scheme and the syntax scope match against the schemes and
        selector from the settings file. You can override this method for example to dynamically evaluate the applicable
        selector, or to ignore certain views even when those would match the static config. Please note that no document
        syncronization messages (textDocument/didOpen, textDocument/didChange, textDocument/didClose, etc.) are sent to
        the server for ignored views.

        This method is called when the view gets opened. To manually trigger this method again, run the
        `lsp_check_applicable` TextCommand for the given view and with a `session_name` keyword argument.

        :param      context:           The plugin context.
        """
        if (syntax := context.view.syntax()) and (selector := context.configuration.selector.strip()):
            scheme, _ = parse_uri(uri_from_view(context.view))
            return scheme in context.configuration.schemes and sublime.score_selector(syntax.scope, selector) > 0
        return False

    @classmethod
    @deprecated("override on_pre_start instead")
    def on_pre_start_async(cls, context: OnPreStartContext) -> None:
        pass

    @classmethod
    async def on_pre_start(cls, context: OnPreStartContext) -> None:
        """
        Called just before the language server process is started.

        Override to perform any preparation needed before startup - for example installing or updating server binaries,
        resolving the working directory, or injecting extra template variables into `context.variables`.

        Mutations to `context.working_directory` and `context.variables` are picked up and used when launching the
        server process.

        Raise `PluginStartError` with a message to abort startup and display a user-visible status message.

        :param      context:    The startup context. `context.configuration`, `context.variables` and
                                `context.working_directory` can be mutated to influence how the server is launched.
        """
        # Historically these methods tended to run relatively slow.
        # We don't want to use Sublime's worker thread for this any longer.
        # Utilize the default thread pool instead.
        # https://docs.python.org/3/library/asyncio-dev.html#running-blocking-code
        await run_on_threadpool(cls.on_pre_start_async, context)

    def __init__(self, weaksession: ref[Session]) -> None:
        """
        Constructs a new instance.

        Called inside `initialize_async` - after the transport is established but before the LSP `initialize`
        request is sent to the server.

        :param weaksession: A weak reference to the `Session`. Resolve it with `self.weaksession()` when needed,
                            but do not store the resulting strong reference as an attribute - doing so creates a
                            reference cycle that prevents garbage collection.
        """
        super().__init__()
        self.weaksession: ref[Session] = weaksession

    def __init_subclass__(cls, **kwargs: Any) -> None:
        cls.name = cls.__module__.split('.')[0]  # pyright: ignore[reportAttributeAccessIssue]
        cls.plugin_storage_path = Path(ST_STORAGE_PATH, cls.name)  # pyright: ignore[reportAttributeAccessIssue]

    async def on_transport_ready(self, context: OnTransportReadyContext) -> None:
        """
        Called before any JSON-RPC communication starts.

        Override to do custom communication with the language server, such as a handshake. The communication is not
        logged. Use the provided context object to read and write bytes. The plugin has exclusive access to both streams
        in the context object until this method returns. Do not read more bytes than belong to the custom communication,
        because those bytes are then missing from the JSON-RPC stream.

        When returning from this async method, the JSON-RPC communication starts. Do not use the session to send
        requests or notifications from this method, because they cannot be sent yet.

        This method must finish within `LSP.plugin.core.sessions.ON_TRANSPORT_READY_TIMEOUT_SEC` seconds. If it raises
        an exception or takes too long, the server is shut down and an error is shown.
        """
        pass

    @deprecated("override on_initialized instead")
    def on_initialized_async(self) -> None:
        pass

    async def on_initialized(self) -> None:
        """
        Called after the `initialized` notification has been sent to the language server.

        Override to perform any post-initialization work, such as sending custom notifications or requests
        that depend on the server's capabilities reported in the `initialize` response.
        """
        pass

    @deprecated("use the client_request_middleware decorator instead")
    def on_pre_send_request_async(self, request: ClientRequest, view: sublime.View | None) -> None:
        """
        Notifies about a request that is about to be sent to the language server.

        A middleware of the `@client_request_middleware` decorator does the same for one request method, and also gets
        the result of the request.

        :param    request:     The request object. The request['params'] can be modified by the plugin.
        :param    view:        The corresponding View if applicable.
        """
        pass

    @deprecated("override on_pre_send_response instead")
    def on_pre_send_response_async(self, response: ClientResponse) -> None:
        pass

    async def on_pre_send_response(self, response: ClientResponse) -> None:
        """
        Notifies about a response that is about to be sent to the language server.

        Called after the LSP client has resolved the response but before it is transmitted
        to the language server. The response['result'] can be modified by the plugin.

        :param    response:    The response object containing 'method', 'params', and 'result'.
        """
        pass

    @deprecated("override on_pre_send_notification instead")
    def on_pre_send_notification_async(self, notification: ClientNotification) -> None:
        pass

    async def on_pre_send_notification(self, notification: ClientNotification) -> None:
        """
        Notifies about a notification that is about to be sent to the language server.

        :param    notification:  The notification object. The notification['params'] can be modified by the plugin.
        """
        pass

    @deprecated("override on_server_request instead")
    def on_server_request_async(self, request: ServerRequest) -> None:
        pass

    async def on_server_request(self, request: ServerRequest) -> None:
        """
        Notifies about a request message that has been received from the language server.

        Called before the request is handled by the LSP package or by a `@request_handler`.

        :param    request:  The request object. The request['params'] field can be modified by the plugin, before it
                            gets further handled by the LSP package.
        """
        pass

    @deprecated("use the client_request_middleware decorator instead")
    def on_server_response_async(self, response: ServerResponse) -> None:
        """
        Notifies about a response message that has been received from the language server.

        Only successful responses are passed to this method. A middleware of the `@client_request_middleware` decorator
        does the same for one request method, and also gets the params of the request and error responses.

        :param    response:  The response object to the request. The response['result'] field can be modified by the
                             plugin, before it gets further handled by the LSP package.
        """
        pass

    @deprecated("override on_server_notification instead")
    def on_server_notification_async(self, notification: ServerNotification) -> None:
        pass

    async def on_server_notification(self, notification: ServerNotification) -> None:
        """
        Notifies about a notification message that has been received from the language server.

        :param    notification:  The notification object.
        """
        pass

    @deprecated("override on_text_changed instead")
    def on_text_changed_async(self, session_buffer: SessionBufferProtocol) -> None:
        pass

    async def on_text_changed(self, session_buffer: SessionBufferProtocol) -> None:
        """Called when the content of the session buffer has changed or a new buffer was opened (debounced)."""
        pass

    def on_selection_modified_async(self, session_view: SessionViewProtocol) -> None:
        """Called after the selection has been modified in a view (debounced)."""
        pass

    @deprecated("override on_session_end instead")
    def on_session_end_async(self, exit_code: int | None, exception: Exception | None) -> None:
        pass

    async def on_session_end(self, exit_code: int | None, exception: Exception | None) -> None:
        """
        Notifies about the session ending (also if the session has crashed). Provides an opportunity to clean up
        any stored state or delete references to the session or plugin instance that would otherwise prevent the
        instance from being garbage-collected.

        If the session hasn't crashed, a shutdown message will be send immediately
        after this method returns. In this case exit_code and exception are None.
        If the session has crashed, the exit_code and an optional exception are provided.

        This API is triggered on the asyncio thread.
        """
        pass


@deprecated('Use LspPlugin instead')
class AbstractPlugin(APIHandler, ABC):

    @classmethod
    @abstractmethod
    def name(cls) -> str:
        """
        A human-friendly name. If your plugin is called "LSP-foobar", then this should return "foobar". If you also
        have your settings file called "LSP-foobar.sublime-settings", then you don't even need to re-implement the
        configuration method (see below).
        """
        raise NotImplementedError

    @classmethod
    def configuration(cls) -> tuple[sublime.Settings, str]:
        """
        Return the Settings object that defines the "command", "selector", and optionally the "initialization_options",
        "env" and "tcp_port" as the first element in the tuple, and the path to the base settings
        filename as the second element in the tuple.

        The second element in the tuple is used to handle "settings" overrides from users properly. For example, if your
        plugin is called LSP-foobar, you would return "Packages/LSP-foobar/LSP-foobar.sublime-settings".

        The "command", "initialization_options" and "env" are subject to template string substitution. The following
        template strings are recognized:

        $file
        $file_base_name
        $file_extension
        $file_name
        $file_path
        $platform
        $project
        $project_base_name
        $project_extension
        $project_name
        $project_path

        These are just the values from window.extract_variables(). Additionally,

        $storage_path The path to the package storage (see AbstractPlugin.storage_path)
        $cache_path   sublime.cache_path()
        $temp_dir     tempfile.gettempdir()
        $home         os.path.expanduser('~')
        $port         A random free TCP-port on localhost in case "tcp_port" is set to 0. This string template can only
                      be used in the "command"

        The "command" and "env" are expanded upon starting the subprocess of the Session. The "initialization_options"
        are expanded upon doing the initialize request. "initialization_options" does not expand $port.

        When you're managing your own server binary, you would typically place it in sublime.cache_path(). So your
        "command" should look like this: "command": ["$cache_path/LSP-foobar/server_binary", "--stdio"]
        """
        name = cls.name()
        basename = f"LSP-{name}.sublime-settings"
        filepath = f"Packages/LSP-{name}/{basename}"
        return sublime.load_settings(basename), filepath

    @classmethod
    def is_applicable(cls, view: sublime.View, config: ClientConfig) -> bool:
        """
        Determine whether the server should run on the given view.

        The default implementation checks whether the URI scheme and the syntax scope match against the schemes and
        selector from the settings file. You can override this method for example to dynamically evaluate the applicable
        selector, or to ignore certain views even when those would match the static config. Please note that no document
        syncronization messages (textDocument/didOpen, textDocument/didChange, textDocument/didClose, etc.) are sent to
        the server for ignored views.

        This method is called when the view gets opened. To manually trigger this method again, run the
        `lsp_check_applicable` TextCommand for the given view and with a `session_name` keyword argument.

        :param      view:             The view
        :param      config:           The config
        """
        if (syntax := view.syntax()) and (selector := config.selector.strip()):
            scheme, _ = parse_uri(uri_from_view(view))
            return scheme in config.schemes and sublime.score_selector(syntax.scope, selector) > 0
        return False

    @classmethod
    def additional_variables(cls) -> dict[str, str] | None:
        """In addition to the above variables, add more variables here to be expanded."""
        return None

    @classmethod
    def storage_path(cls) -> str:
        """
        The storage path. Use this as your base directory to install server files. Its path is '$DATA/Package Storage'.

        You should have an additional subdirectory preferably the same name as your plugin. For instance:

        ```python
        from LSP.plugin import AbstractPlugin
        import os


        class MyPlugin(AbstractPlugin):

            @classmethod
            def name(cls) -> str:
                return "my-plugin"

            @classmethod
            def basedir(cls) -> str:
                # Do everything relative to this directory
                return os.path.join(cls.storage_path(), cls.name())
        ```
        """
        return ST_STORAGE_PATH

    @classmethod
    def needs_update_or_installation(cls) -> bool:
        """
        If this plugin manages its own server binary, then this is the place to check whether the binary needs
        an update, or whether it needs to be installed before starting the language server.
        """
        return False

    @classmethod
    def install_or_update(cls) -> None:
        """
        Do the actual update/installation of the server binary. This runs in a separate thread, so don't spawn threads
        yourself here.
        """
        pass

    @classmethod
    def can_start(cls, window: sublime.Window, initiating_view: sublime.View,
                  workspace_folders: list[WorkspaceFolder], configuration: ClientConfig) -> str | None:
        """
        Determines ability to start. This is called after needs_update_or_installation and after install_or_update.
        So you may assume that if you're managing your server binary, then it is already installed when this
        classmethod is called.

        :param      window:             The window
        :param      initiating_view:    The initiating view
        :param      workspace_folders:  The workspace folders
        :param      configuration:      The configuration

        :returns:   A string describing the reason why we should not start a language server session, or None if we
                    should go ahead and start a session.
        """
        return None

    @classmethod
    def on_pre_start(cls, window: sublime.Window, initiating_view: sublime.View,
                     workspace_folders: list[WorkspaceFolder], configuration: ClientConfig) -> str | None:
        """
        Callback invoked just before the language server subprocess is started. This is the place to do last-minute
        adjustments to your "command" or "initialization_options" in the passed-in "configuration" argument, or change
        the order of the workspace folders. You can also choose to return a custom working directory, but consider that
        a language server should not care about the working directory.

        :param      window:             The window
        :param      initiating_view:    The initiating view
        :param      workspace_folders:  The workspace folders, you can modify these
        :param      configuration:      The configuration, you can modify this one

        :returns:   A desired working directory, or None if you don't care
        """
        return None

    @classmethod
    def on_post_start(cls, window: sublime.Window, initiating_view: sublime.View,
                      workspace_folders: list[WorkspaceFolder], configuration: ClientConfig) -> None:
        """
        Callback invoked when the subprocess was just started.

        :param      window:             The window
        :param      initiating_view:    The initiating view
        :param      workspace_folders:  The workspace folders
        :param      configuration:      The configuration
        """
        pass

    @classmethod
    def markdown_language_id_to_st_syntax_map(cls) -> MarkdownLangMap | None:
        """
        Override this method to tweak the syntax highlighting of code blocks in popups from your language server.
        The returned object should be a dictionary exactly in the form of mdpopup's language_map setting.

        See: https://facelessuser.github.io/sublime-markdown-popups/settings/#mdpopupssublime_user_lang_map

        :returns:   The markdown language map, or None
        """
        return None

    def __init__(self, weaksession: ref[Session]) -> None:
        """
        Constructs a new instance. Your instance is constructed after a response to the initialize request.

        :param      weaksession:  A weak reference to the Session. You can grab a strong reference through
                                  self.weaksession(), but don't hold on to that reference.
        """
        super().__init__()
        self.weaksession = weaksession

    def on_settings_changed(self, settings: DottedDict) -> None:
        """
        Override this method to alter the settings that are returned to the server for the
        workspace/didChangeConfiguration notification and the workspace/configuration requests.

        :param      settings:      The settings that the server should receive.
        """
        pass

    def on_workspace_configuration(self, params: ConfigurationItem, configuration: Any) -> Any:
        """
        Override to augment configuration returned for the workspace/configuration request.

        :param      params:         A ConfigurationItem for which configuration is requested.
        :param      configuration:  The pre-resolved configuration for given params using the settings object or None.

        :returns: The resolved configuration for given params.
        """
        return configuration

    def on_pre_server_command(self, command: ExecuteCommandParams, done_callback: Callable[[], None]) -> bool:
        """
        Intercept a command that is about to be sent to the language server.

        :param    command:        The payload containing a "command" and optionally "arguments".
        :param    done_callback:  The callback that you promise to invoke when you return true.

        :returns: True if *YOU* will handle this command plugin-side, false otherwise. You must invoke the
                  passed `done_callback` when you're done.
        """
        return False

    def on_pre_send_request_async(self, request_id: int, request: Request[Any, Any]) -> None:
        """
        Notifies about a request that is about to be sent to the language server.
        This API is triggered on the asyncio thread.

        :param    request_id:  The request ID.
        :param    request:     The request object. The request params can be modified by the plugin.
        """
        pass

    def on_pre_send_notification_async(self, notification: Notification[Any]) -> None:
        """
        Notifies about a notification that is about to be sent to the language server.
        This API is triggered on the asyncio thread.

        :param    notification:  The notification object. The notification params can be modified by the plugin.
        """
        pass

    def on_server_response_async(self, method: str, response: Response[Any]) -> None:
        """
        Notifies about a response message that has been received from the language server.
        Only successful responses are passed to this method.

        :param    method:    The method of the request.
        :param    response:  The response object to the request. The response.result field can be modified by the
                             plugin, before it gets further handled by the LSP package.
        """
        pass

    def on_server_notification_async(self, notification: Notification[Any]) -> None:
        """
        Notifies about a notification message that has been received from the language server.

        :param    notification:  The notification object.
        """
        pass

    def on_open_uri_async(self, uri: DocumentUri, callback: Callable[[str | None, str, str], None]) -> bool:
        """
        Called when a language server reports to open an URI. If you know how to handle this URI, then return True and
        invoke the passed-in callback some time.

        The arguments of the provided callback work as follows:

        - The first argument is the title of the view that will be populated with the content of a new scratch view.
          If `None` is passed, no new view will be opened and the other arguments are ignored.
        - The second argument is the content of the view.
        - The third argument is the syntax to apply for the new view.
        """
        return False

    def on_session_buffer_changed_async(self, session_buffer: SessionBufferProtocol) -> None:
        """Called when the content of the session buffer has changed or a new buffer was opened."""
        pass

    def on_selection_modified_async(self, session_view: SessionViewProtocol) -> None:
        """Called after the selection has been modified in a view (debounced)."""
        pass

    def on_session_end_async(self, exit_code: int | None, exception: Exception | None) -> None:
        """
        Notifies about the session ending (also if the session has crashed). Provides an opportunity to clean up
        any stored state or delete references to the session or plugin instance that would otherwise prevent the
        instance from being garbage-collected.

        If the session hasn't crashed, a shutdown message will be send immediately
        after this method returns. In this case exit_code and exception are None.
        If the session has crashed, the exit_code and an optional exception are provided.

        This API is triggered on the asyncio thread.
        """
        pass
