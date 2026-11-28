from __future__ import annotations

from ..protocol import CodeAction
from ..protocol import CodeActionContext
from ..protocol import CodeActionKind
from ..protocol import CodeActionParams
from ..protocol import CodeActionTriggerKind
from ..protocol import Command
from ..protocol import Diagnostic
from ..protocol import DiagnosticSeverity
from ..protocol import DiagnosticTag
from ..protocol import DocumentDiagnosticParams
from ..protocol import DocumentDiagnosticReport
from ..protocol import DocumentDiagnosticReportKind
from ..protocol import DocumentLink
from ..protocol import DocumentLinkParams
from ..protocol import DocumentOnTypeFormattingOptions
from ..protocol import DocumentOnTypeFormattingParams
from ..protocol import DocumentUri
from ..protocol import FullDocumentDiagnosticReport
from ..protocol import InlayHintParams
from ..protocol import LSPErrorCodes
from ..protocol import RelatedFullDocumentDiagnosticReport
from ..protocol import SemanticTokens
from ..protocol import SemanticTokensDelta
from ..protocol import SemanticTokensDeltaParams
from ..protocol import SemanticTokensParams
from ..protocol import SemanticTokensRangeParams
from ..protocol import TextDocumentSaveReason
from ..protocol import TextDocumentSyncKind
from ..protocol import UnchangedDocumentDiagnosticReport
from .api import AbstractPlugin
from .api import LspPlugin
from .code_lens import CodeLensCache
from .code_lens import LspToggleCodeLensesCommand
from .core.aio import TaskContainer
from .core.constants import AUTO_CLOSE_BRACKETS
from .core.constants import ChangeEventAction
from .core.constants import CODE_LENS_ANNOTATION_SCOPE
from .core.constants import DIAGNOSTIC_TAG_SCOPES
from .core.constants import DOCUMENT_LINK_FLAGS
from .core.constants import RegionKey
from .core.constants import RequestFlags
from .core.constants import SEMANTIC_TOKEN_FLAGS
from .core.constants import SEMANTIC_TOKENS_MAP
from .core.constants import SUPPORTED_DIAGNOSTIC_TAGS
from .core.edit import apply_text_edits
from .core.logging import debug
from .core.logging import exceptions_log
from .core.protocol import Error
from .core.protocol import Request
from .core.protocol import ResolvedCodeLens
from .core.sessions import is_diagnostic_server_cancellation_data
from .core.sessions import RequestController
from .core.sessions import Session
from .core.sessions import SessionViewProtocol
from .core.settings import userprefs
from .core.type_converters import range_to_region
from .core.types import Capabilities
from .core.types import DebouncerNonThreadSafe
from .core.types import FEATURES_TIMEOUT
from .core.types import SemanticToken
from .core.url import normalize_uri
from .core.views import diagnostic_severity
from .core.views import DiagnosticSeverityData
from .core.views import did_change
from .core.views import did_close
from .core.views import did_open
from .core.views import did_save
from .core.views import document_color_params
from .core.views import entire_content_range
from .core.views import first_selection_region
from .core.views import formatting_options
from .core.views import lsp_color_to_phantom
from .core.views import MissingUriError
from .core.views import region_to_range
from .core.views import text_document_identifier
from .core.views import text_document_position_params
from .core.views import will_save
from .diagnostics import DiagnosticsIdentifier
from .diagnostics import DOCUMENT_DIAGNOSTICS_RETRIGGER_DELAY
from .inlay_hint import inlay_hint_to_phantom
from dataclasses import dataclass
from typing import Any
from typing import cast
from typing import Literal
from typing import TYPE_CHECKING
from typing import TypeVar
from typing_extensions import deprecated
from typing_extensions import TypeGuard
from weakref import WeakSet
import asyncio
import itertools
import sublime
import time

if TYPE_CHECKING:
    from .core.promise import Promise

# What `SessionBuffer.purge_changes` does with the requests that follow a change: make them right away, defer them until
# a later purge, or skip them.
AfterChange = Literal['now', 'defer', 'skip']

_SemanticTokensParamsT = TypeVar('_SemanticTokensParamsT', SemanticTokensParams, SemanticTokensRangeParams)

# If the total number of characters in the file exceeds this limit, try to send a semantic tokens request only for the
# visible part first when the file was just opened
HUGE_FILE_SIZE = 50000


def is_full_document_diagnostic_report(
    diagnostic_report: FullDocumentDiagnosticReport | UnchangedDocumentDiagnosticReport
) -> TypeGuard[FullDocumentDiagnosticReport]:
    return diagnostic_report['kind'] == DocumentDiagnosticReportKind.Full


def is_related_full_document_diagnostic_report(
    diagnostic_report: DocumentDiagnosticReport
) -> TypeGuard[RelatedFullDocumentDiagnosticReport]:
    return diagnostic_report['kind'] == DocumentDiagnosticReportKind.Full


class PendingChanges:

    __slots__ = ('version', 'changes')

    def __init__(self, version: int, changes: list[sublime.TextChange]) -> None:
        self.version = version
        self.changes = list(changes)

    def update(self, version: int, changes: list[sublime.TextChange]) -> None:
        self.version = version
        self.changes.extend(changes)


@dataclass
class PendingDocumentDiagnosticRequest:
    version: int
    request: RequestController


class SemanticTokensData:

    __slots__ = (
        'data', 'result_id', 'active_region_keys', 'tokens', 'view_change_count', 'pending_response')

    def __init__(self) -> None:
        self.data: list[int] = []
        self.result_id: str | None = None
        self.active_region_keys: set[int] = set()
        self.tokens: list[SemanticToken] = []
        self.view_change_count = 0
        self.pending_response: RequestController | None = None

    async def cancel(self) -> None:
        if self.pending_response:
            self.pending_response, pending_response = None, self.pending_response
            await pending_response.cancel()


class SessionBuffer(TaskContainer):
    """
    Holds state per session per buffer.

    It stores the URI, handles document synchronization for the buffer, and stores/receives diagnostics for the
    buffer. The diagnostics are then published further to the views attached to this buffer. It also maintains the
    dynamically registered capabilities applicable to this particular buffer.
    """

    def __init__(self, session_view: SessionViewProtocol, buffer_id: int, uri: DocumentUri) -> None:
        super().__init__()
        view = session_view.view
        self.opened = False
        # Every SessionBuffer has its own personal capabilities due to "dynamic registration".
        self.capabilities = Capabilities()
        self._session = session_view.session
        self._session_views: WeakSet[SessionViewProtocol] = WeakSet()
        self._session_views.add(session_view)
        self._last_known_uri = uri
        self._id = buffer_id
        self._pending_changes: PendingChanges | None = None
        self.pending_refreshes: RequestFlags = RequestFlags.NONE
        self._diagnostics: list[tuple[Diagnostic, sublime.Region]] = []
        self.diagnostics_data_per_severity: dict[tuple[DiagnosticSeverity, bool], DiagnosticSeverityData] = {}
        self._diagnostics_versions: dict[DiagnosticsIdentifier, int] = {}
        self.diagnostics_flags = 0
        self._diagnostics_are_visible = False
        self.supported_diagnostic_tags: set[DiagnosticTag] = set()
        self._document_diagnostic_pending_requests: dict[DiagnosticsIdentifier, PendingDocumentDiagnosticRequest | None] = {}  # ruff: ignore[line-too-long]
        self._last_synced_version = 0
        # The version whose follow-up requests were deferred by `purge_changes`. They are made by the next purge with
        # `after_change='now'`.
        self._deferred_after_change_version: int | None = None
        self._last_text_change_time = 0.0
        self._diagnostics_debouncer_async = DebouncerNonThreadSafe(self)
        self._color_phantoms = sublime.PhantomSet(view, "lsp_color")
        self._document_links: list[DocumentLink] = []
        self.semantic_tokens = SemanticTokensData()
        self._semantic_region_keys: dict[str, int] = {}
        self._semantic_highlighting_supported_by_color_scheme = False
        self._supported_custom_tokens: set[str] = set()
        self._last_semantic_region_key = 0
        self._inlay_hints_phantom_set = sublime.PhantomSet(view, "lsp_inlay_hints")
        self._is_saving = False
        self._has_changed_during_save = False
        self._code_lenses = CodeLensCache()
        self.code_lens_annotation_color: str = ''
        self._dynamically_registered_commands: dict[str, list[str]] = {}
        self._supported_commands: set[str] = set()
        self._on_type_formatting_triggers: tuple[str, ...] = ()
        self._update_supported_commands()
        self._update_on_type_formatting_triggers()
        try:
            self._update_color_scheme_rules(view)
        except KeyError:
            # Happens when the view is already closed in the meantime.
            pass

    @property
    def session(self) -> Session:
        return self._session

    @property
    def session_views(self) -> WeakSet[SessionViewProtocol]:
        return self._session_views

    @property
    def diagnostics(self) -> list[tuple[Diagnostic, sublime.Region]]:
        return self._diagnostics

    @property
    def last_synced_version(self) -> int:
        return self._last_synced_version

    def on_session_view_initialized(self, view: sublime.View) -> None:
        self.create_task(self._check_did_open(view))

    async def _check_did_open(self, view: sublime.View) -> None:
        if not self.opened and self.should_notify_did_open():
            language_id = self.get_language_id()
            if not language_id:
                # we're closing
                return
            try:
                notification = did_open(view, language_id)
            except MissingUriError:
                # Closed tab. Just forget about it.
                return
            # Note: set these *before* the await point. Otherwise concurrent tasks may send textDocument/didOpen twice,
            # or text changes made while awaiting may be discarded.
            self.opened = True
            version = view.change_count()
            self._last_synced_version = version
            await self.session.notify(notification)
            try:
                request_flags = self._get_request_flags(view)
                if request_flags & RequestFlags.DOCUMENT_COLOR:
                    self.create_task(self._do_color_boxes(view, version))
                self.create_task(self.do_document_diagnostic(view, version))
                if request_flags & RequestFlags.SEMANTIC_TOKENS:
                    self.create_task(self.do_semantic_tokens(view, view.size() > HUGE_FILE_SIZE))
                if request_flags & RequestFlags.INLAY_HINT:
                    self.create_task(self.do_inlay_hints(view))
                self.create_task(self.do_code_lenses(view))
                if userprefs().link_highlight_style == 'underline':
                    self.create_task(self._do_document_link(view, version))
            except MissingUriError:
                return
            await self.session.notify_plugin_on_session_buffer_change(self)

    async def _check_did_close(self, view: sublime.View) -> None:
        if self.opened and self.should_notify_did_close():
            self.opened = False
            await self.purge_changes(view, after_change='skip')
            await self.session.notify(did_close(uri=self._last_known_uri))

    def get_uri(self) -> DocumentUri | None:
        for sv in self.session_views:
            return sv.get_uri()
        return None

    def get_language_id(self) -> str | None:
        for sv in self.session_views:
            return sv.get_language_id()
        return None

    def get_view_in_group(self, group: int = -1) -> sublime.View:
        if group == -1:
            group = self.session.window.active_group()
        for sv in self.session_views:
            if view := sv.get_view_for_group(group):
                return view
        return next(iter(self.session_views)).view

    @property
    @deprecated("Use get_language_id() instead")
    def language_id(self) -> str:
        """Deprecated: use get_language_id."""
        return self.get_language_id() or ""

    def add_session_view(self, sv: SessionViewProtocol) -> None:
        self.session_views.add(sv)
        sv.handle_code_lenses_async(self._filter_supported_code_lenses())

    async def remove_session_view(self, sv: SessionViewProtocol) -> list[Exception]:
        self._clear_semantic_token_regions(sv.view)
        self.session_views.discard(sv)
        if len(self.session_views) == 0:
            return await self._on_before_destroy(sv.view)
        return []

    async def _on_before_destroy(self, view: sublime.View) -> list[Exception]:
        self.remove_all_inlay_hints()
        # With pull diagnostics, the client is responsible to update or clear diagnostics when appropriate.
        # Clear all diagnostics for this view if the file is outside of the workspace folders, so that they don't
        # clutter the diagnostics panel and the Goto Diagnostics quick panel.
        if self.session.diagnostics.has_provider() and (
                not (workspace_folders := self.session.get_workspace_folders()) or
                not any(folder.includes_uri(self._last_known_uri) for folder in workspace_folders)
            ):
            self.session.clear_diagnostics_for_uri(self._last_known_uri)
        self._color_phantoms.update([])
        # If the session is exiting then there's no point in sending textDocument/didClose and there's also no point
        # in unregistering ourselves from the session.
        if not self.session.exiting:
            # Only send textDocument/didClose when we are the only view left (i.e. there are no other clones).
            await self._check_did_close(view)
            self.session.unregister_session_buffer_async(self)
        return await self.cancel_all_tasks()

    def register_capability_async(
        self,
        registration_id: str,
        capability_path: str,
        registration_path: str,
        options: dict[str, Any],
        suppress_requests: bool
    ) -> None:
        self.capabilities.register(registration_id, capability_path, registration_path, options)
        view: sublime.View | None = None
        for sv in self.session_views:
            sv.on_capability_added_async(registration_id, capability_path, options)
            if view is None:
                view = sv.view
        if view is not None:
            if capability_path.startswith("textDocumentSync."):
                self.create_task(self._check_did_open(view))
            elif capability_path.startswith("diagnosticProvider"):
                if not suppress_requests:
                    self.create_task(self.do_document_diagnostic(view, view.change_count()))
            elif capability_path.startswith("codeLensProvider"):
                if not suppress_requests:
                    self.create_task(self.do_code_lenses(view))
            elif capability_path == "executeCommandProvider":
                self._dynamically_registered_commands[registration_id] = options['commands']
                self._update_supported_commands()
            elif capability_path == "documentOnTypeFormattingProvider":
                self._update_on_type_formatting_triggers()

    def unregister_capability_async(
        self,
        registration_id: str,
        capability_path: str,
        registration_path: str
    ) -> None:
        discarded = self.capabilities.unregister(registration_id, capability_path, registration_path)
        if discarded is None:
            return
        for sv in self.session_views:
            sv.on_capability_removed_async(registration_id, capability_path)
        if capability_path == "executeCommandProvider":
            self._dynamically_registered_commands.pop(registration_id)
            self._update_supported_commands()
        elif capability_path == "documentOnTypeFormattingProvider":
            self._update_on_type_formatting_triggers()

    def get_capability(self, capability_path: str) -> Any | None:
        if self.session.config.is_disabled_capability(capability_path):
            return None
        value = self.capabilities.get(capability_path)
        return value if value is not None else self.session.capabilities.get(capability_path)

    def has_capability(self, capability_path: str) -> bool:
        value = self.get_capability(capability_path)
        return value is not False and value is not None

    def text_sync_kind(self) -> TextDocumentSyncKind:
        value = self.capabilities.text_sync_kind()
        return value if value != TextDocumentSyncKind.None_ else self.session.text_sync_kind()

    def should_notify_did_open(self) -> bool:
        return self.capabilities.should_notify_did_open() or self.session.should_notify_did_open()

    def should_notify_will_save(self) -> bool:
        return self.capabilities.should_notify_will_save() or self.session.should_notify_will_save()

    def should_notify_did_save(self) -> tuple[bool, bool]:
        do_it, include_text = self.capabilities.should_notify_did_save()
        return (do_it, include_text) if do_it else self.session.should_notify_did_save()

    def should_notify_did_close(self) -> bool:
        return self.capabilities.should_notify_did_close() or self.session.should_notify_did_close()

    def on_text_changed(
        self, view: sublime.View, change_count: int, changes: list[sublime.TextChange], action: ChangeEventAction
    ) -> None:
        if change_count <= self._last_synced_version:
            return
        self._last_text_change_time = time.time()
        last_change = changes[-1]
        if last_change.a.pt == 0 and last_change.b.pt == 0 and not last_change.str and view.size() != 0:
            # Issue https://github.com/sublimehq/sublime_text/issues/3323
            # A special situation when view changes externally. We receive two changes,
            # one that removes all content and one that has 0,0,'' parameters.
            return
        purge = False
        if self._pending_changes is None:
            self._pending_changes = PendingChanges(change_count, changes)
            purge = True
        elif self._pending_changes.version < change_count:
            self._pending_changes.update(change_count, changes)
            purge = True
        if not purge:
            return
        self.create_task(self._cancel_pending_requests())
        if (
            userprefs().format_on_type
            and last_change.len_utf16 == 0
            and (params := self._get_on_type_formatting_params_async(view, action, last_change.str))
        ):

            async def purge_changes_and_do_on_type_formatting() -> None:
                await self.purge_changes(view)
                if (
                    (result := await self.session.request(Request.onTypeFormatting(params, view)))
                    and not isinstance(result, Error)
                    and view.is_valid()
                    and change_count == view.change_count()
                ):
                    await apply_text_edits(view, result)

            self.create_task(purge_changes_and_do_on_type_formatting())
        else:

            async def maybe_purge_later() -> None:
                await asyncio.sleep(FEATURES_TIMEOUT / 1000)
                if view.is_valid() and change_count == view.change_count():
                    await self.purge_changes(view)

            self.create_task(maybe_purge_later())

    async def _cancel_pending_requests(self) -> None:
        for identifier in list(self._document_diagnostic_pending_requests):
            if pending := self._document_diagnostic_pending_requests[identifier]:
                await pending.request.cancel()
                if self._document_diagnostic_pending_requests.get(identifier) is pending:
                    self._document_diagnostic_pending_requests[identifier] = None
        if self.semantic_tokens.pending_response:
            await self.semantic_tokens.cancel()

    async def on_revert(self, view: sublime.View) -> None:
        self._pending_changes = None  # Don't bother with pending changes
        version = view.change_count()
        await self.session.notify(did_change(view, version, None))
        await self._on_after_change(view, version)

    on_reload = on_revert

    async def purge_changes(self, view: sublime.View, *, after_change: AfterChange = 'now') -> None:
        """
        Send the pending changes to the server.

        The changes are usually sent after the user stopped typing for `FEATURES_TIMEOUT`, but features that need the
        current text sooner, like linked editing, send them right away.

        :param      after_change:  What to do with the requests that follow a change, see `_on_after_change`. With
                                   `'now'` they are made right away, also for changes that were sent earlier with
                                   `'defer'`. With `'defer'` they are made by the next purge with `'now'`, at the latest
                                   after the user stopped typing. The requests would otherwise be made, and mostly
                                   cancelled again, on every key press. With `'skip'` they are not made, and requests
                                   that are still deferred are dropped.
        """
        if self._pending_changes is None:
            if after_change == 'defer':
                return
            version = self._deferred_after_change_version
            self._deferred_after_change_version = None
            if after_change == 'now' and version is not None:
                # The changes were sent with `after_change='defer'`. Make the requests that follow them now.
                await self._on_after_change(view, version)
            return
        sync_kind = self.text_sync_kind()
        if sync_kind == TextDocumentSyncKind.None_:
            return
        if sync_kind == TextDocumentSyncKind.Full:
            changes = None
            version = view.change_count() or self._pending_changes.version
        else:
            changes = self._pending_changes.changes
            version = self._pending_changes.version
        # Note: set _pending_changes to None *now*, not *after* the await point. Otherwise pending changes may arrive
        # that might be discarded, resulting in a completely messed up state between the lang server and the editor.
        self._pending_changes = None
        try:
            await self.session.notify(did_change(view, version, changes))
            self._last_synced_version = version
        except MissingUriError:
            return  # we're closing
        await self.session.notify_plugin_on_session_buffer_change(self)
        if after_change == 'defer':
            self._deferred_after_change_version = version
            return
        self._deferred_after_change_version = None
        if after_change == 'now':
            await self._on_after_change(view, version)

    async def _on_after_change(self, view: sublime.View, version: int) -> None:
        """
        Make the requests that follow a change of the document, like for pull diagnostics, semantic tokens, inlay hints,
        document colors, document links and code lenses.
        """
        if self._is_saving:
            self._has_changed_during_save = True
            return
        try:
            request_flags = self._get_request_flags(view)
            if request_flags & RequestFlags.DOCUMENT_COLOR:
                self.create_task(self._do_color_boxes(view, version))
            self.create_task(self.do_document_diagnostic(view, version))
            if request_flags & RequestFlags.SEMANTIC_TOKENS:
                self.create_task(self.do_semantic_tokens(view))
            if userprefs().link_highlight_style == 'underline':
                self.create_task(self._do_document_link(view, version))
            if request_flags & RequestFlags.INLAY_HINT:
                self.create_task(self.do_inlay_hints(view))
            self.create_task(self.do_code_lenses(view))
        except MissingUriError:
            pass

    async def on_pre_save(self, view: sublime.View) -> None:
        self._is_saving = True
        if self.should_notify_will_save():
            await self.purge_changes(view)
            # TextDocumentSaveReason.Manual
            await self.session.notify(will_save(self._last_known_uri, TextDocumentSaveReason.Manual))

    async def on_post_save(self, view: sublime.View, new_uri: DocumentUri) -> None:
        self._is_saving = False
        if new_uri != self._last_known_uri:
            await self._check_did_close(view)
            self._last_known_uri = new_uri
            await self._check_did_open(view)
        else:
            send_did_save, include_text = self.should_notify_did_save()
            if send_did_save:
                await self.purge_changes(view)
                await self.session.notify(did_save(view, include_text, self._last_known_uri))
        if self._has_changed_during_save:
            self._has_changed_during_save = False
            await self._on_after_change(view, view.change_count())
        self.session.do_workspace_diagnostics_async()

    def on_userprefs_changed_async(self) -> None:
        if userprefs().link_highlight_style == 'underline':
            if view := self.some_view():
                self.create_task(self._do_document_link(view, view.change_count()))
        else:
            self._redraw_document_links_async()
        if userprefs().semantic_highlighting:
            self.set_pending_refresh(RequestFlags.SEMANTIC_TOKENS)
        else:
            self.clear_semantic_tokens_async()
        for sv in self.session_views:
            sv.on_userprefs_changed_async()

    def on_color_scheme_changed(self, view: sublime.View) -> None:
        self._update_color_scheme_rules(view)

    def some_view(self) -> sublime.View | None:
        if not self.session_views:
            return None
        # Prefer active view if possible
        active_view = self.session.window.active_view()
        for sv in self.session_views:
            if sv.view == active_view and sv.view.is_valid():
                return active_view
        for sv in self.session_views:
            if sv.view.is_valid():
                return sv.view
        return None

    def set_pending_refresh(self, flags: RequestFlags) -> None:
        """
        Mark the request type(s) given by `flags` as pending for refresh. New requests according to the marked types
        will be sent the next time when a view of this SessionBuffer gets activated.
        """
        self.pending_refreshes |= flags

    def _reset_pending_refresh(self, flags: RequestFlags) -> None:
        """Reset the refresh marker for the request type(s) given by `flags`."""
        self.pending_refreshes &= ~flags

    def _update_color_scheme_rules(self, view: sublime.View) -> None:
        # Color scheme rules for diagnostic tags
        self.supported_diagnostic_tags = set(
            tag for tag, scope in DIAGNOSTIC_TAG_SCOPES.items() if 'background' in view.style_for_scope(scope)
        )
        # Color scheme rule for code lens annotations
        self.code_lens_annotation_color = view.style_for_scope(CODE_LENS_ANNOTATION_SCOPE)['foreground']
        # Color scheme rules for semantic highlighting
        token_general_style = view.style_for_scope('meta.semantic-token')
        self._semantic_highlighting_supported_by_color_scheme = 'background' in token_general_style
        self._supported_custom_tokens.clear()
        if not self._semantic_highlighting_supported_by_color_scheme:
            self.clear_semantic_tokens_async()
            return
        token_types: list[str] | None = self.get_capability('semanticTokensProvider.legend.tokenTypes')
        if not token_types:
            return
        source_line = token_general_style['source_line']
        source_column = token_general_style['source_column']
        for token_type in token_types:
            if token_type in SEMANTIC_TOKENS_MAP:
                continue
            token_type_style = view.style_for_scope(f'meta.semantic-token.{token_type.lower()}')
            if token_type_style['source_line'] != source_line or token_type_style['source_column'] != source_column:
                # If the source location for this token type differs from the generic semantic tokens rule, it means
                # that there is a specific rule in the color scheme for this token type.
                self._supported_custom_tokens.add(token_type)

    def _update_supported_commands(self) -> None:
        self._supported_commands = {'editor.action.showReferences'}  # Handled on client side in Session.execute_command
        if commands := self.session.get_capability('executeCommandProvider.commands'):
            self._supported_commands.update(commands)
        self._supported_commands.update(itertools.chain.from_iterable(self._dynamically_registered_commands.values()))
        if isinstance(self.session.plugin, LspPlugin):
            self._supported_commands.update(self.session.plugin._command_handler_map.keys())

    def _get_request_flags(self, view: sublime.View) -> RequestFlags:
        if session_view := self.session.session_view_for_view_async(view):
            return session_view.get_request_flags()
        return RequestFlags.NONE

    # --- textDocument/documentColor -----------------------------------------------------------------------------------

    async def _do_color_boxes(self, view: sublime.View, version: int) -> None:
        if self.has_capability("colorProvider"):
            response = await self.session.request(Request.documentColor(document_color_params(view), view))
            if isinstance(response, Error):
                return
            if view.change_count() == version:
                phantoms = [lsp_color_to_phantom(view, color_info) for color_info in response] if response else []
                sublime.set_timeout(lambda: self._color_phantoms.update(phantoms))

    def clear_color_boxes_async(self) -> None:
        sublime.set_timeout(lambda: self._color_phantoms.update([]))

    # --- textDocument/documentLink ------------------------------------------------------------------------------------

    async def _do_document_link(self, view: sublime.View, version: int) -> None:
        if self.has_capability("documentLinkProvider"):
            params: DocumentLinkParams = {'textDocument': text_document_identifier(view)}
            response = await self.session.request(Request.documentLink(params, view))
            if isinstance(response, Error):
                return
            if view.change_count() == version:
                self._document_links = response or []
                self._redraw_document_links_async()

    def _redraw_document_links_async(self) -> None:
        if self._document_links and userprefs().link_highlight_style == "underline":
            view = self.some_view()
            if not view:
                return
            regions = [range_to_region(view, link["range"]) for link in self._document_links]
            for sv in self.session_views:
                sv.view.add_regions(
                    RegionKey.DOCUMENT_LINK, regions, scope="markup.underline.link.lsp", flags=DOCUMENT_LINK_FLAGS)
        else:
            for sv in self.session_views:
                sv.view.erase_regions(RegionKey.DOCUMENT_LINK)

    def get_document_link_at_point(self, view: sublime.View, point: int) -> DocumentLink | None:
        for link in self._document_links:
            if range_to_region(view, link["range"]).contains(point):
                return link
        return None

    def update_document_link(self, new_link: DocumentLink) -> None:
        new_link_range = new_link["range"]
        for link in self._document_links:
            if link["range"] == new_link_range:
                self._document_links.remove(link)
                self._document_links.append(new_link)
                break

    # --- textDocument/diagnostic --------------------------------------------------------------------------------------

    async def do_document_diagnostic(
        self, view: sublime.View, version: int, *, forced_update: bool = False
    ) -> None:
        mgr = self.session.manager()
        if not mgr or mgr.should_ignore_diagnostics(self._last_known_uri, self.session.config):
            return
        if version < view.change_count():
            # If the document content changed in the meanwhile, new diagnostic requests will automatically be triggered
            # from _on_after_change_async after the didChange notification.
            return

        task = asyncio.gather(
            *(
                self._do_document_diagnostic(view, identifier, version, forced_update=forced_update)
                for identifier in self.session.diagnostics.get_identifiers(view)
            ),
            return_exceptions=True,
        )
        self._reset_pending_refresh(RequestFlags.DIAGNOSTIC)
        exceptions_log(
            f"Error while pulling diagnostics from {self.session.config.name}",
            [result for result in await task if isinstance(result, Exception)]
        )

    async def _do_document_diagnostic(
        self, view: sublime.View, identifier: DiagnosticsIdentifier, version: int, *, forced_update: bool = False
    ) -> None:
        if version == self._diagnostics_versions.get(identifier, -1) and not forced_update:
            return
        # Canceling yields to the event loop, so a concurrent task may have started a new request in the meanwhile.
        while pending := self._document_diagnostic_pending_requests.get(identifier):
            if pending.version == version and not forced_update:
                return
            self._document_diagnostic_pending_requests[identifier] = None
            await pending.request.cancel()
        try:
            params: DocumentDiagnosticParams = {'textDocument': text_document_identifier(view)}
        except MissingUriError:
            return
        if identifier:
            params['identifier'] = identifier
        if (result_id := self.session.diagnostics_result_ids.get((self._last_known_uri, identifier))) is not None:
            params['previousResultId'] = result_id
        req = self.session.request(Request.documentDiagnostic(params, view))
        pending = PendingDocumentDiagnosticRequest(version, req)
        self._document_diagnostic_pending_requests[identifier] = pending
        error: Error | None = None
        response = await req
        if isinstance(response, Error):
            if response.code == LSPErrorCodes.ServerCancelled:
                error = response
            elif response.code != LSPErrorCodes.RequestCancelled:
                debug(f"error loading diagnostics: {response}")
        else:
            self._diagnostics_versions[identifier] = version
            self.session.diagnostics_result_ids[(self._last_known_uri, identifier)] = response.get('resultId')
            diagnostics = response['items'] if is_related_full_document_diagnostic_report(response) else None
            self.session.handle_diagnostics_async(self._last_known_uri, identifier, version, diagnostics)
            if related_documents := response.get('relatedDocuments'):
                for uri, report in related_documents.items():
                    uri = normalize_uri(uri)
                    self.session.diagnostics_result_ids[(uri, identifier)] = report.get('resultId')
                    diagnostics = report['items'] if is_full_document_diagnostic_report(report) else None
                    self.session.handle_diagnostics_async(uri, identifier, None, diagnostics)
        if self._document_diagnostic_pending_requests.get(identifier) is pending:
            self._document_diagnostic_pending_requests[identifier] = None
        if error and is_diagnostic_server_cancellation_data(error.data) and error.data['retriggerRequest']:
            # Retrigger the request after a short delay, but only if there are no additional changes to the
            # buffer in the meanwhile, because in that case a new request will be sent automatically after the
            # didChange notification.
            await asyncio.sleep(DOCUMENT_DIAGNOSTICS_RETRIGGER_DELAY / 1000.0)
            if version == view.change_count():
                self.create_task(self._do_document_diagnostic(view, identifier, version))

    # --- textDocument/publishDiagnostics ------------------------------------------------------------------------------

    def on_diagnostics_async(
        self, raw_diagnostics: list[Diagnostic], version: int | None, visible_session_views: set[SessionViewProtocol]
    ) -> None:
        view = self.some_view()
        if view is None:
            return
        change_count = view.change_count()
        if version is None:
            version = change_count
        elif version != change_count:
            return
        diagnostics_version = version
        diagnostics: list[tuple[Diagnostic, sublime.Region]] = []
        data_per_severity: dict[tuple[DiagnosticSeverity, bool], DiagnosticSeverityData] = {}
        for diagnostic in raw_diagnostics:
            region = range_to_region(view, diagnostic["range"])
            severity = diagnostic_severity(diagnostic)
            key = (severity, len(view.split_by_newlines(region)) > 1)
            data = data_per_severity.get(key)
            if data is None:
                data = DiagnosticSeverityData()
                data_per_severity[key] = data
            if tags := diagnostic.get('tags', []):
                has_supported_tag = False
                for tag in tags:
                    if tag in SUPPORTED_DIAGNOSTIC_TAGS:
                        data.regions_with_tag.setdefault(tag, []).append(region)
                        has_supported_tag = True
                if not has_supported_tag:
                    data.regions.append(region)
            else:
                data.regions.append(region)
            diagnostics.append((diagnostic, region))
        self.diagnostics_data_per_severity = data_per_severity

        def present() -> None:
            self._diagnostics = diagnostics
            self._diagnostics_are_visible = bool(diagnostics)
            for sv in self.session_views:
                sv.present_diagnostics_async(sv in visible_session_views)

        self._diagnostics_debouncer_async.cancel_pending()
        if self._diagnostics_are_visible:
            # Old diagnostics are visible. Update immediately.
            present()
        else:
            # There were no diagnostics visible before. Show them a bit later.
            delay_in_seconds = userprefs().diagnostics_delay_ms / 1000.0 + self._last_text_change_time - time.time()
            if view.is_auto_complete_visible():
                delay_in_seconds += userprefs().diagnostics_additional_delay_auto_complete_ms / 1000.0
            if delay_in_seconds <= 0.0:
                present()
            else:
                self._diagnostics_debouncer_async.debounce(
                    present,
                    timeout_ms=int(1000.0 * delay_in_seconds),
                    condition=lambda: bool(view and view.is_valid() and view.change_count() == diagnostics_version),
                )

    def has_latest_diagnostics(self) -> bool:
        if view := self.some_view():
            view_version = view.change_count()
            return all(
                self._diagnostics_versions.get(identifier) == view_version
                for identifier in self.session.diagnostics.get_identifiers(view)
            )
        return False

    # --- textDocument/onTypeFormatting --------------------------------------------------------------------------------

    def _update_on_type_formatting_triggers(self) -> None:
        capability: DocumentOnTypeFormattingOptions | None = self.get_capability('documentOnTypeFormattingProvider')
        if capability:
            trigger_characters = (capability['firstTriggerCharacter'], *capability.get('moreTriggerCharacter', []))
            # Two-character pairs where the first character matches the trigger character.
            trigger_pairs = (pair for pair in AUTO_CLOSE_BRACKETS if pair[0] in trigger_characters)
            self._on_type_formatting_triggers = (*trigger_characters, *trigger_pairs)
        else:
            self._on_type_formatting_triggers = ()

    def _get_on_type_formatting_params_async(
        self, view: sublime.View, action: ChangeEventAction, text: str
    ) -> DocumentOnTypeFormattingParams | None:
        if not self._on_type_formatting_triggers or \
                not (self._get_request_flags(view) & RequestFlags.ON_TYPE_FORMATTING):
            return None
        if action == ChangeEventAction.TYPE:
            for trigger in self._on_type_formatting_triggers:
                if text.endswith(trigger):
                    return self._create_on_type_formatting_params_async(view, trigger)
            return None
        if action == ChangeEventAction.INSERT_NEWLINE:
            if '\n' in self._on_type_formatting_triggers and text.rstrip(' ').endswith('\n'):
                return self._create_on_type_formatting_params_async(view, '\n')
            return None
        return None

    def _create_on_type_formatting_params_async(
        self, view: sublime.View, trigger: str
    ) -> DocumentOnTypeFormattingParams | None:
        if (selection := first_selection_region(view)) is not None:
            return {
                **text_document_position_params(view, selection.a),
                'options': formatting_options(view.settings()),
                'ch': trigger[0],
            }
        return None

    # --- textDocument/semanticTokens ----------------------------------------------------------------------------------

    async def do_semantic_tokens(self, view: sublime.View, only_viewport: bool = False) -> None:
        if not userprefs().semantic_highlighting:
            return
        if not self.has_capability("semanticTokensProvider"):
            return
        if not self._semantic_highlighting_supported_by_color_scheme:
            return
        if self.semantic_tokens.pending_response:
            pending_response, self.semantic_tokens.pending_response = self.semantic_tokens.pending_response, None
            await pending_response.cancel()
        self.semantic_tokens.view_change_count = view.change_count()
        self._reset_pending_refresh(RequestFlags.SEMANTIC_TOKENS)
        try:
            if only_viewport and self.has_capability("semanticTokensProvider.range"):
                await self._do_semantic_tokens(view, Request.semanticTokensRange({
                    "textDocument": text_document_identifier(view),
                    "range": region_to_range(view, view.visible_region())
                }, view), only_viewport)
            elif self.semantic_tokens.result_id and self.has_capability("semanticTokensProvider.full.delta"):
                await self._do_semantic_tokens_delta(Request.semanticTokensFullDelta({
                    "textDocument": text_document_identifier(view),
                    "previousResultId": self.semantic_tokens.result_id
                }, view))
            elif self.has_capability("semanticTokensProvider.full"):
                await self._do_semantic_tokens(view, Request.semanticTokensFull({
                    "textDocument": text_document_identifier(view),
                }, view))
            elif self.has_capability("semanticTokensProvider.range"):
                await self._do_semantic_tokens(view, Request.semanticTokensRange({
                    "textDocument": text_document_identifier(view),
                    "range": entire_content_range(view)
                }, view))
        except BaseException:
            self.semantic_tokens.result_id = None
            raise

    async def _do_semantic_tokens(
        self,
        view: sublime.View,
        request: Request[_SemanticTokensParamsT, SemanticTokens | None],
        only_viewport: bool = False,
    ) -> None:
        pending_response = self.session.request(request)
        self.semantic_tokens.pending_response = pending_response
        try:
            response = await pending_response
        finally:
            if self.semantic_tokens.pending_response is pending_response:
                self.semantic_tokens.pending_response = None
        if isinstance(response, Error):
            self.semantic_tokens.result_id = None
            return
        if response:
            self.semantic_tokens.result_id = response.get("resultId")
            self.semantic_tokens.data = response["data"]
            self._draw_semantic_tokens_async()
        if only_viewport:
            # now request semantic tokens for the full file
            self.create_task(self.do_semantic_tokens(view))

    async def _do_semantic_tokens_delta(
        self,
        request: Request[SemanticTokensDeltaParams, SemanticTokens | SemanticTokensDelta | None]
    ) -> None:
        pending_response = self.session.request(request)
        self.semantic_tokens.pending_response = pending_response
        try:
            response = await pending_response
        finally:
            if self.semantic_tokens.pending_response is pending_response:
                self.semantic_tokens.pending_response = None
        if isinstance(response, Error):
            self.semantic_tokens.result_id = None
            return
        if response:
            self.semantic_tokens.result_id = response.get("resultId")
            if "edits" in response:  # response is of type SemanticTokensDelta
                for semantic_tokens_edit in response["edits"]:
                    start = semantic_tokens_edit["start"]
                    end = start + semantic_tokens_edit["deleteCount"]
                    del self.semantic_tokens.data[start:end]
                    data = semantic_tokens_edit.get("data")
                    if data:
                        self.semantic_tokens.data[start:start] = data
            elif "data" in response:  # response is of type SemanticTokens
                self.semantic_tokens.data = response["data"]
            self._draw_semantic_tokens_async()

    def _draw_semantic_tokens_async(self) -> None:
        view = self.some_view()
        if view is None:
            return
        self.semantic_tokens.tokens.clear()
        scope_regions: dict[int, tuple[str, list[sublime.Region]]] = {}
        prev_line = 0
        prev_col_utf16 = 0
        types_legend = tuple(cast('list[str]', self.get_capability('semanticTokensProvider.legend.tokenTypes')))
        modifiers_legend = tuple(cast('list[str]', self.get_capability('semanticTokensProvider.legend.tokenModifiers')))
        for idx in range(0, len(self.semantic_tokens.data), 5):
            delta_line = self.semantic_tokens.data[idx]
            delta_start_utf16 = self.semantic_tokens.data[idx + 1]
            length_utf16 = self.semantic_tokens.data[idx + 2]
            token_type_encoded = self.semantic_tokens.data[idx + 3]
            token_modifiers_encoded = self.semantic_tokens.data[idx + 4]
            line = prev_line + delta_line
            col_utf16 = prev_col_utf16 + delta_start_utf16 if delta_line == 0 else delta_start_utf16
            a = view.text_point_utf16(line, col_utf16, clamp_column=False)
            b = view.text_point_utf16(line, col_utf16 + length_utf16, clamp_column=False)
            r = sublime.Region(a, b)
            prev_line = line
            prev_col_utf16 = col_utf16
            token_type, token_modifiers, scope = self.session.decode_semantic_token(
                types_legend, modifiers_legend, token_type_encoded, token_modifiers_encoded)
            if scope is None and token_type in self._supported_custom_tokens:
                if token_modifiers:
                    scope = f'meta.semantic-token.{token_type.lower()}.{token_modifiers[0].lower()}.lsp'
                else:
                    scope = f'meta.semantic-token.{token_type.lower()}.lsp'
            self.semantic_tokens.tokens.append(SemanticToken(r, token_type, token_modifiers))
            if scope:
                scope_regions.setdefault(self._get_semantic_region_key_for_scope(scope), (scope, []))[1].append(r)
        # don't update regions if there were additional changes to the buffer in the meantime
        if self.semantic_tokens.view_change_count != view.change_count():
            return
        session_name = self.session.config.name
        for region_key in self.semantic_tokens.active_region_keys.copy():
            if region_key not in scope_regions:
                self.semantic_tokens.active_region_keys.remove(region_key)
                for sv in self.session_views:
                    sv.view.erase_regions(f"lsp_semantic_{session_name}_{region_key}")
        for region_key, (scope, regions) in scope_regions.items():
            if region_key not in self.semantic_tokens.active_region_keys:
                self.semantic_tokens.active_region_keys.add(region_key)
            for sv in self.session_views:
                sv.view.add_regions(
                    f"lsp_semantic_{session_name}_{region_key}", regions, scope, flags=SEMANTIC_TOKEN_FLAGS)

    def _get_semantic_region_key_for_scope(self, scope: str) -> int:
        if scope not in self._semantic_region_keys:
            self._last_semantic_region_key += 1
            self._semantic_region_keys[scope] = self._last_semantic_region_key
        return self._semantic_region_keys[scope]

    def _clear_semantic_token_regions(self, view: sublime.View) -> None:
        session_name = self.session.config.name
        for region_key in self.semantic_tokens.active_region_keys:
            view.erase_regions(f"lsp_semantic_{session_name}_{region_key}")

    def get_semantic_tokens(self) -> list[SemanticToken]:
        return self.semantic_tokens.tokens

    def clear_semantic_tokens_async(self) -> None:
        for sv in self.session_views:
            self._clear_semantic_token_regions(sv.view)

    # --- textDocument/inlayHint ----------------------------------------------------------------------------------

    async def do_inlay_hints(self, view: sublime.View) -> None:
        if not self.has_capability("inlayHintProvider"):
            return
        window = view.window()
        if not window:
            return
        if not window.settings().get('lsp_show_inlay_hints'):
            self.remove_all_inlay_hints()
            return
        params: InlayHintParams = {
            "textDocument": text_document_identifier(view),
            "range": entire_content_range(view)
        }
        self._reset_pending_refresh(RequestFlags.INLAY_HINT)
        response = await self.session.request(Request.inlayHint(params, view))
        if isinstance(response, Error):
            return
        if response:
            if not (current_view := self.some_view()):
                return
            phantoms = [inlay_hint_to_phantom(current_view, inlay_hint, self.session) for inlay_hint in response]
            sublime.set_timeout(lambda: self.present_inlay_hints(phantoms))
        else:
            sublime.set_timeout(self.remove_all_inlay_hints)

    def present_inlay_hints(self, phantoms: list[sublime.Phantom]) -> None:
        self._inlay_hints_phantom_set.update(phantoms)

    def remove_inlay_hint_phantom(self, phantom_uuid: str) -> None:
        new_phantoms = list(filter(
            lambda p: getattr(p, 'lsp_uuid', None) != phantom_uuid,
            self._inlay_hints_phantom_set.phantoms)
        )
        self._inlay_hints_phantom_set.update(new_phantoms)

    def remove_all_inlay_hints(self) -> None:
        self._inlay_hints_phantom_set.update([])

    # --- textDocument/codeAction --------------------------------------------------------------------------------------

    @deprecated("use SessionBuffer.request_code_actions instead")
    def request_code_actions_async(
        self,
        view: sublime.View,
        region: sublime.Region,
        diagnostics: list[Diagnostic],
        kinds: list[str | CodeActionKind] | None = None,
        trigger_kind: CodeActionTriggerKind = CodeActionTriggerKind.Automatic,
        *,
        progress: bool = False,
    ) -> Promise[list[Command | CodeAction] | Error | None]:
        return self.create_task_and_wrap_in_promise(
            self.request_code_actions(view, region, diagnostics, kinds, trigger_kind, progress=progress)
        )

    async def request_code_actions(
        self,
        view: sublime.View,
        region: sublime.Region,
        diagnostics: list[Diagnostic],
        kinds: list[str | CodeActionKind] | None = None,
        trigger_kind: CodeActionTriggerKind = CodeActionTriggerKind.Automatic,
        *,
        progress: bool = False,
    ) -> list[Command | CodeAction] | Error | None:
        context: CodeActionContext = {
            'diagnostics': diagnostics,
            'triggerKind': trigger_kind
        }
        if kinds:
            context['only'] = kinds
        params: CodeActionParams = {
            'textDocument': text_document_identifier(view),
            'range': region_to_range(view, region),
            'context': context
        }
        return await self.session.request(Request.codeAction(params, view, progress=progress))

    # --- textDocument/codeLens ----------------------------------------------------------------------------------------

    async def do_code_lenses(self, view: sublime.View) -> None:
        if not self.has_capability('codeLensProvider'):
            return
        if not LspToggleCodeLensesCommand.are_enabled(view.window()):
            return
        for sv in self.session_views:
            if sv.view == view:
                await asyncio.gather(
                    *(
                        data.cancel()
                        for data in sv.active_requests.values()
                        if data.request.method == 'codeLens/resolve'
                    )
                )
                break
        self._reset_pending_refresh(RequestFlags.CODE_LENS)
        code_lenses = await self.session.request(
            Request('textDocument/codeLens', {'textDocument': text_document_identifier(view)}, view)
        )
        if not isinstance(code_lenses, Error):
            self._code_lenses.handle_response_async(code_lenses or [])
            await self.resolve_visible_code_lenses(view)

    async def resolve_visible_code_lenses(self, view: sublime.View) -> None:
        if self.has_capability('codeLensProvider.resolveProvider'):
            await asyncio.gather(
                *(
                    code_lens.resolve(self.session, view)
                    for code_lens in self._code_lenses.unresolved_visible_code_lenses(view)
                ),
                return_exceptions=True,
            )
        supported_code_lenses = self._filter_supported_code_lenses()
        for sv in self.session_views:
            sv.handle_code_lenses_async(supported_code_lenses)

    def _filter_supported_code_lenses(self) -> list[ResolvedCodeLens]:
        code_lenses_with_command = self._code_lenses.code_lenses_with_command()
        if isinstance(self.session.plugin, AbstractPlugin):
            # We can't filter out any commands, because we don't know which commands are handled by the
            # AbstractPlugin.on_pre_server_command API method. Code lenses which are not handled by that method or by
            # the server will be shown, but are not functional.
            return code_lenses_with_command
        supported_code_lenses: list[ResolvedCodeLens] = []
        # Filter out CodeLenses with commands that are not handled by the language server or plugin
        for code_lens in code_lenses_with_command:
            command_name = code_lens['command']['command']
            if command_name in self._supported_commands:
                supported_code_lenses.append(code_lens)
            else:
                self.session.check_log_unsupported_command(command_name)
        return supported_code_lenses

    # ------------------------------------------------------------------------------------------------------------------

    def __str__(self) -> str:
        return f'{self.session.config.name}:{self._id}:{self.get_uri()}'
