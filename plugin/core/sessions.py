from __future__ import annotations

from ...protocol import AnnotatedTextEdit
from ...protocol import ApplyWorkspaceEditParams
from ...protocol import ApplyWorkspaceEditResult
from ...protocol import ChangeAnnotation
from ...protocol import ChangeAnnotationIdentifier
from ...protocol import ClientCapabilities
from ...protocol import CodeAction
from ...protocol import CodeActionKind
from ...protocol import CodeActionTag
from ...protocol import CodeActionTriggerKind
from ...protocol import Command
from ...protocol import CompletionItemKind
from ...protocol import CompletionItemTag
from ...protocol import ConfigurationParams
from ...protocol import CreateFile
from ...protocol import DeleteFile
from ...protocol import Diagnostic
from ...protocol import DiagnosticOptions
from ...protocol import DiagnosticServerCancellationData
from ...protocol import DiagnosticSeverity
from ...protocol import DidChangeConfigurationParams
from ...protocol import DidChangeWatchedFilesRegistrationOptions
from ...protocol import DidChangeWorkspaceFoldersParams
from ...protocol import DocumentDiagnosticReportKind
from ...protocol import DocumentLink
from ...protocol import DocumentUri
from ...protocol import ErrorCodes
from ...protocol import ExecuteCommandParams
from ...protocol import FailureHandlingKind
from ...protocol import FileCreate
from ...protocol import FileDelete
from ...protocol import FileEvent
from ...protocol import FileRename
from ...protocol import FileSystemWatcher
from ...protocol import FoldingRangeKind
from ...protocol import GeneralClientCapabilities
from ...protocol import InitializeParams
from ...protocol import InitializeResult
from ...protocol import InsertTextMode
from ...protocol import Location
from ...protocol import LocationLink
from ...protocol import LogMessageParams
from ...protocol import LSPAny
from ...protocol import LSPErrorCodes
from ...protocol import LSPObject
from ...protocol import MarkdownClientCapabilities
from ...protocol import MarkupKind
from ...protocol import MessageActionItem
from ...protocol import PositionEncodingKind
from ...protocol import PrepareSupportDefaultBehavior
from ...protocol import PreviousResultId
from ...protocol import ProgressParams
from ...protocol import ProgressToken
from ...protocol import PublishDiagnosticsParams
from ...protocol import Range
from ...protocol import RegistrationParams
from ...protocol import RenameFile
from ...protocol import ResourceOperationKind
from ...protocol import SemanticTokenModifiers
from ...protocol import SemanticTokenTypes
from ...protocol import ShowDocumentParams
from ...protocol import ShowDocumentResult
from ...protocol import ShowMessageParams
from ...protocol import ShowMessageRequestParams
from ...protocol import SignatureHelpTriggerKind
from ...protocol import SnippetTextEdit
from ...protocol import SymbolKind
from ...protocol import SymbolTag
from ...protocol import TextDocumentClientCapabilities
from ...protocol import TextDocumentContentRefreshParams
from ...protocol import TextDocumentContentResult
from ...protocol import TextDocumentEdit
from ...protocol import TextDocumentSyncKind
from ...protocol import TextEdit
from ...protocol import TokenFormat
from ...protocol import UnregistrationParams
from ...protocol import WatchKind
from ...protocol import WindowClientCapabilities
from ...protocol import WorkDoneProgressBegin
from ...protocol import WorkDoneProgressCreateParams
from ...protocol import WorkDoneProgressEnd
from ...protocol import WorkDoneProgressReport
from ...protocol import WorkspaceClientCapabilities
from ...protocol import WorkspaceDiagnosticParams
from ...protocol import WorkspaceDiagnosticReport
from ...protocol import WorkspaceDiagnosticReportPartialResult
from ...protocol import WorkspaceDocumentDiagnosticReport
from ...protocol import WorkspaceEdit
from ...protocol import WorkspaceFolder as LspWorkspaceFolder
from ...protocol import WorkspaceFullDocumentDiagnosticReport
from ..api import AbstractPlugin
from ..api import APIHandler
from ..api import ClientRequestMiddleware
from ..api import LspPlugin
from ..api import notification_handler
from ..api import OnTransportReadyContext
from ..api import PostResponseCallback
from ..api import request_handler
from ..api import SendRequest
from ..diagnostics import DiagnosticsIdentifier
from ..diagnostics import DiagnosticsStorage
from ..diagnostics import WORKSPACE_DIAGNOSTICS_RETRIGGER_DELAY
from ..locationpicker import LocationPicker
from .aio import gather_and_flatten_exceptions
from .aio import run_on_asyncio_thread
from .aio import run_on_main_thread
from .aio import TaskContainer
from .aio import tick
from .constants import ChangeEventAction
from .constants import MarkdownLangMap
from .constants import MARKO_MD_PARSER_VERSION
from .constants import RequestFlags
from .constants import SEMANTIC_TOKENS_MAP
from .constants import SUPPORTED_DIAGNOSTIC_TAGS
from .edit import is_create_file
from .edit import is_delete_file
from .edit import is_rename_file
from .edit import is_text_document_edit
from .edit import WorkspaceEditSummary
from .file_watcher import DEFAULT_WATCH_KIND
from .file_watcher import file_watcher_event_type_to_lsp_file_change_type
from .file_watcher import FileWatcher
from .file_watcher import FileWatcherEvent
from .file_watcher import get_file_watcher_implementation
from .file_watcher import lsp_watch_kind_to_file_watcher_event_types
from .logging import debug
from .logging import exception_log
from .logging import exceptions_log
from .logging import printf
from .open import center_selection
from .open import open_externally
from .open import open_file
from .open import open_resource
from .progress import WindowProgressReporter
from .promise import PackagedTask
from .promise import Promise
from .protocol import ClientNotification
from .protocol import ClientRequest
from .protocol import ClientResponse
from .protocol import Error
from .protocol import JSONRPCMessage
from .protocol import Notification
from .protocol import P_contra
from .protocol import R
from .protocol import Request
from .protocol import ResolvedCodeLens
from .protocol import Response
from .protocol import ResponseError
from .protocol import ServerNotification
from .protocol import ServerRequest
from .protocol import ServerResponse
from .protocol import TextPosition
from .settings import globalprefs
from .settings import userprefs
from .transports import Transport
from .transports import TransportCallbacks
from .types import Capabilities
from .types import ClientConfig
from .types import diff
from .types import DocumentSelectorMatcher
from .types import method2attr
from .types import method_to_capability
from .types import SemanticToken
from .types import sublime_pattern_to_glob
from .url import filename_to_uri
from .url import normalize_uri
from .url import parse_uri
from .version import __version__
from .views import entire_content
from .views import entire_content_region
from .views import first_selection_region
from .views import get_uri_and_range_from_location
from .views import kind_contains_other_kind
from .views import MissingUriError
from .views import mutable
from .views import uri_from_view
from .workspace import is_subpath_of
from .workspace import WorkspaceFolder
from abc import ABC
from abc import abstractmethod
from dataclasses import dataclass
from enum import IntFlag
from functools import lru_cache
from functools import partial
from pathlib import Path
from typing import Any
from typing import Callable
from typing import cast
from typing import Coroutine
from typing import Generator
from typing import Generic
from typing import Literal
from typing import overload
from typing import Protocol
from typing import TYPE_CHECKING
from typing import TypeVar
from typing_extensions import deprecated
from typing_extensions import TypeAlias
from typing_extensions import TypeGuard
from urllib.parse import urldefrag
from urllib.parse import urlparse
from weakref import WeakSet
import asyncio
import itertools
import mdpopups
import os
import sublime
import threading
import weakref

if TYPE_CHECKING:
    from .active_request import ActiveRequest
    from .collections import DottedDict


T = TypeVar('T')


InitCallback: TypeAlias = Callable[['Session', bool], None]


class ViewStateActions(IntFlag):
    NONE = 0
    SAVE = 1
    CLOSE = 2


def is_workspace_full_document_diagnostic_report(
    report: WorkspaceDocumentDiagnosticReport
) -> TypeGuard[WorkspaceFullDocumentDiagnosticReport]:
    return report['kind'] == DocumentDiagnosticReportKind.Full


def is_diagnostic_server_cancellation_data(data: Any) -> TypeGuard[DiagnosticServerCancellationData]:
    return isinstance(data, dict) and 'retriggerRequest' in data


def get_semantic_tokens_map(custom_tokens_map: dict[str, str] | None) -> tuple[tuple[str, str], ...]:
    tokens_scope_map = SEMANTIC_TOKENS_MAP.copy()
    if custom_tokens_map is not None:
        tokens_scope_map.update(custom_tokens_map)
    return tuple(sorted(tokens_scope_map.items()))  # make map hashable


@lru_cache
def decode_semantic_token(
    types_legend: tuple[str, ...],
    modifiers_legend: tuple[str, ...],
    tokens_scope_map: tuple[tuple[str, str], ...],
    token_type_encoded: int,
    token_modifiers_encoded: int
) -> tuple[str, list[str], str | None]:
    """
    Converts the token type and token modifiers from encoded numbers into names, based on the legend from
    the server. It also returns the corresponding scope name, which will be used for the highlighting color, either
    derived from a predefined scope map if the token type is one of the types defined in the LSP specs, or from a scope
    for custom token types if it was added in the client configuration (will be `None` if no scope has been defined for
    the custom token type).
    """
    token_type = types_legend[token_type_encoded]
    token_modifiers = [
        modifiers_legend[idx] for idx, val in enumerate(reversed(f'{token_modifiers_encoded:b}')) if val == '1'
    ]
    scope = None
    tokens_scope_map_dict = dict(tokens_scope_map)  # Convert hashable tokens/scope map back to dict for easy lookup
    for token_modifier in token_modifiers:
        # We can only include a single modifier in the scope name. First match for the fallback scope wins.
        if fallback_scope := tokens_scope_map_dict.get(f'{token_type}.{token_modifier}'):
            scope = f'{fallback_scope} meta.semantic-token.{token_type.lower()}.{token_modifier.lower()}.lsp'
            break
    else:
        if fallback_scope := tokens_scope_map_dict.get(token_type):
            modifier = f'.{token_modifiers[0].lower()}' if token_modifiers else ''
            scope = f'{fallback_scope} meta.semantic-token.{token_type.lower()}{modifier}.lsp'
    return token_type, token_modifiers, scope


class Manager(ABC):
    """A Manager is a container of Sessions."""

    # Observers

    @property
    @abstractmethod
    def window(self) -> sublime.Window:
        """The window associated with this manager."""
        raise NotImplementedError

    @abstractmethod
    def get_session(self, config_name: str, file_path: str | None = None) -> Session | None:
        """Gets the session by name and optional file path."""
        raise NotImplementedError

    @abstractmethod
    def get_sessions(self) -> Generator[Session, None, None]:
        """Gets the running sessions."""
        raise NotImplementedError

    @abstractmethod
    def get_project_path(self, file_path: str) -> str | None:
        """Get the project path for the given file."""
        raise NotImplementedError

    @abstractmethod
    def should_ignore_diagnostics(self, uri: DocumentUri, configuration: ClientConfig) -> str | None:
        """Should the diagnostics for this URI be shown in the view? Return a reason why not."""

    # Mutators

    @abstractmethod
    async def start(self, config: ClientConfig, listener: AbstractViewListener) -> Session | None:
        """
        Start a new Session with the given configuration. The listener is the listener that caused this method to
        be called.

        Returns the initialized Session object, or None if nothing was started.
        """
        raise NotImplementedError

    @abstractmethod
    def on_diagnostics_updated(self) -> None:
        raise NotImplementedError

    # Event callbacks

    @abstractmethod
    async def on_post_exit(self, session: Session, exit_code: int, exception: Exception | None) -> None:
        """The given Session has stopped with the given exit code."""
        raise NotImplementedError

    @abstractmethod
    async def handle_message_request(
        self, config_name: str, params: ShowMessageRequestParams
    ) -> MessageActionItem | None:
        ...

    @abstractmethod
    def handle_show_message(self, config_name: str, params: ShowMessageParams) -> None:
        ...

    @abstractmethod
    def handle_log_message(self, config_name: str, params: LogMessageParams) -> None:
        ...

    @abstractmethod
    def handle_stderr_log(self, config_name: str, message: str) -> None:
        ...

    @abstractmethod
    def notify_did_create_files(self, created_files: list[FileCreate]) -> None:
        ...

    @abstractmethod
    def notify_did_rename_files(self, renamed_files: list[FileRename]) -> None:
        ...

    @abstractmethod
    def notify_did_delete_files(self, deleted_files: list[FileDelete]) -> None:
        ...


def get_initialize_params(
    variables: dict[str, str], workspace_folders: list[WorkspaceFolder], config: ClientConfig
) -> InitializeParams:
    symbol_kinds = list(SymbolKind)
    symbol_tags = list(SymbolTag)
    semantic_token_types = [member.value for member in SemanticTokenTypes]
    semantic_token_modifiers = [member.value for member in SemanticTokenModifiers]
    if config.semantic_tokens is not None:
        for token in config.semantic_tokens:
            token_type, _, token_modifier = token.partition('.')
            if token_type not in semantic_token_types:
                semantic_token_types.append(token_type)
            if token_modifier and token_modifier not in semantic_token_modifiers:
                semantic_token_modifiers.append(token_modifier)
    supported_markup_kinds = [MarkupKind.Markdown, MarkupKind.PlainText]
    first_folder = workspace_folders[0] if workspace_folders else None
    markdown_capabilities: MarkdownClientCapabilities = {
        "parser": "marko",  # https://github.com/frostming/marko
        "version": MARKO_MD_PARSER_VERSION
    } if MARKO_MD_PARSER_VERSION else {
        "parser": "Python-Markdown",  # https://python-markdown.github.io
        "version": mdpopups.markdown.__version__  # pyright: ignore[reportAttributeAccessIssue]
    }
    general_capabilities: GeneralClientCapabilities = {
        "staleRequestSupport": {
            "cancel": True,
            "retryOnContentModified": []
        },
        # https://microsoft.github.io/language-server-protocol/specification#regExp
        "regularExpressions": {
            # https://www.sublimetext.com/docs/completions.html#ver-dev
            # https://www.boost.org/doc/libs/1_64_0/libs/regex/doc/html/boost_regex/syntax/perl_syntax.html
            # ECMAScript syntax is a subset of Perl syntax
            "engine": "ECMAScript"
        },
        "markdown": markdown_capabilities,
        "positionEncodings": [PositionEncodingKind.UTF16]
    }
    text_document_capabilities: TextDocumentClientCapabilities = {
        "synchronization": {
            "dynamicRegistration": True,
            "willSave": True,
            "willSaveWaitUntil": True,
            "didSave": True
        },
        "completion": {
            "dynamicRegistration": True,
            "completionItem": {
                "snippetSupport": True,
                "documentationFormat": supported_markup_kinds,
                "deprecatedSupport": True,
                "tagSupport": {
                    "valueSet": list(CompletionItemTag)
                },
                "insertReplaceSupport": True,
                "resolveSupport": {
                    "properties": ["detail", "documentation", "additionalTextEdits"]
                },
                "insertTextModeSupport": {
                    "valueSet": [InsertTextMode.AdjustIndentation]
                },
                "labelDetailsSupport": True
            },
            "completionItemKind": {
                "valueSet": list(CompletionItemKind)
            },
            "insertTextMode": InsertTextMode.AdjustIndentation,
            "completionList": {
                "itemDefaults": ["editRange", "insertTextFormat", "data"]
            }
        },
        "hover": {
            "dynamicRegistration": True,
            "contentFormat": supported_markup_kinds
        },
        "signatureHelp": {
            "dynamicRegistration": True,
            "signatureInformation": {
                "documentationFormat": supported_markup_kinds,
                "parameterInformation": {
                    "labelOffsetSupport": True
                },
                "activeParameterSupport": True,
                "noActiveParameterSupport": True
            },
            "contextSupport": True
        },
        "declaration": {
            "dynamicRegistration": True,
            "linkSupport": True
        },
        "definition": {
            "dynamicRegistration": True,
            "linkSupport": True
        },
        "typeDefinition": {
            "dynamicRegistration": True,
            "linkSupport": True
        },
        "implementation": {
            "dynamicRegistration": True,
            "linkSupport": True
        },
        "references": {
            "dynamicRegistration": True
        },
        "documentHighlight": {
            "dynamicRegistration": True
        },
        "documentSymbol": {
            "dynamicRegistration": True,
            "symbolKind": {
                "valueSet": symbol_kinds
            },
            "hierarchicalDocumentSymbolSupport": True,
            "tagSupport": {
                "valueSet": symbol_tags
            }
        },
        "codeAction": {
            "dynamicRegistration": True,
            "codeActionLiteralSupport": {
                "codeActionKind": {
                    "valueSet": [
                        CodeActionKind.QuickFix,
                        CodeActionKind.Refactor,
                        CodeActionKind.RefactorExtract,
                        CodeActionKind.RefactorInline,
                        CodeActionKind.RefactorRewrite,
                        CodeActionKind.SourceFixAll,
                        CodeActionKind.SourceOrganizeImports,
                    ]
                }
            },
            "isPreferredSupport": True,
            "dataSupport": True,
            "resolveSupport": {
                "properties": [
                    "edit"
                ]
            },
            "tagSupport": {
                "valueSet": [CodeActionTag.LLMGenerated]
            }
        },
        "codeLens": {
            "dynamicRegistration": True,
            "resolveSupport": {
                "properties": ["command"]
            }
        },
        "documentLink": {
            "dynamicRegistration": True,
            "tooltipSupport": True
        },
        "colorProvider": {
            "dynamicRegistration": True
        },
        "formatting": {
            "dynamicRegistration": True
        },
        "rangeFormatting": {
            "dynamicRegistration": True,
            "rangesSupport": True
        },
        "onTypeFormatting": {
            "dynamicRegistration": True
        },
        "rename": {
            "dynamicRegistration": True,
            "prepareSupport": True,
            "prepareSupportDefaultBehavior": PrepareSupportDefaultBehavior.Identifier,
            "honorsChangeAnnotations": True
        },
        "publishDiagnostics": {
            "relatedInformation": True,
            "tagSupport": {
                "valueSet": SUPPORTED_DIAGNOSTIC_TAGS
            },
            "versionSupport": True,
            "codeDescriptionSupport": True,
            "dataSupport": True
        },
        "linkedEditingRange": {
            "dynamicRegistration": True
        },
        "foldingRange": {
            "dynamicRegistration": True,
            "foldingRangeKind": {
                "valueSet": list(FoldingRangeKind)
            }
        },
        "selectionRange": {
            "dynamicRegistration": True
        },
        "callHierarchy": {
            "dynamicRegistration": True
        },
        "semanticTokens": {
            "dynamicRegistration": True,
            "requests": {
                "range": True,
                "full": {
                    "delta": True
                }
            },
            "tokenTypes": semantic_token_types,
            "tokenModifiers": semantic_token_modifiers,
            "formats": [TokenFormat.Relative],
            "overlappingTokenSupport": False,
            "multilineTokenSupport": True,
            "augmentsSyntaxTokens": True
        },
        "typeHierarchy": {
            "dynamicRegistration": True
        },
        "inlayHint": {
            "dynamicRegistration": True,
            "resolveSupport": {
                "properties": ["textEdits", "label.command"]
            }
        },
        "diagnostic": {
            "dynamicRegistration": True,
            "relatedDocumentSupport": True,
            "relatedInformation": True,
            "tagSupport": {
                "valueSet": SUPPORTED_DIAGNOSTIC_TAGS
            },
            "codeDescriptionSupport": True,
            "markupMessageSupport": True,
            "dataSupport": True
        }
    }
    workspace_capabilites: WorkspaceClientCapabilities = {
        "applyEdit": True,
        "workspaceEdit": {
            "documentChanges": True,
            "resourceOperations": [
                ResourceOperationKind.Create,
                ResourceOperationKind.Rename,
                ResourceOperationKind.Delete
            ],
            "failureHandling": FailureHandlingKind.Abort,
            "normalizesLineEndings": True,
            "changeAnnotationSupport": {
                "groupsOnLabel": False
            },
            "metadataSupport": True,
            "snippetEditSupport": True
        },
        "didChangeConfiguration": {
            "dynamicRegistration": True
        },
        "symbol": {
            "dynamicRegistration": True,
            "symbolKind": {
                "valueSet": symbol_kinds
            },
            "tagSupport": {
                "valueSet": symbol_tags
            },
            "resolveSupport": {
                "properties": ["location.range"]
            }
        },
        "executeCommand": {
            "dynamicRegistration": True
        },
        "workspaceFolders": True,
        "configuration": True,
        "semanticTokens": {
            "refreshSupport": True
        },
        "codeLens": {
            "refreshSupport": True
        },
        "fileOperations": {
            "dynamicRegistration": True,
            "didRename": True,
            "willRename": True
        },
        "inlayHint": {
            "refreshSupport": True
        },
        "diagnostics": {
            "refreshSupport": True
        },
        "textDocumentContent": {
            "dynamicRegistration": True
        }
    }
    window_capabilities: WindowClientCapabilities = {
        "workDoneProgress": True,
        "showMessage": {
            "messageActionItem": {
                "additionalPropertiesSupport": True
            }
        },
        "showDocument": {
            "support": True
        }
    }
    capabilities: ClientCapabilities = {
        "general": general_capabilities,
        "textDocument": text_document_capabilities,
        "workspace": workspace_capabilites,
        "window": window_capabilities,
    }
    if config.experimental_capabilities is not None:
        capabilities['experimental'] = cast('LSPObject', config.experimental_capabilities)
    if get_file_watcher_implementation():
        workspace_capabilites["didChangeWatchedFiles"] = {
            "dynamicRegistration": True,
            "relativePatternSupport": True
        }
    return {
        "processId": os.getpid(),
        "clientInfo": {
            "name": "Sublime Text LSP",
            "version": ".".join(map(str, __version__))
        },
        "locale": "en",
        "rootUri": first_folder.uri() if first_folder else None,
        "rootPath": first_folder.path if first_folder else None,
        "workspaceFolders": [folder.to_lsp() for folder in workspace_folders] if workspace_folders else None,
        "capabilities": capabilities,
        "initializationOptions": cast('LSPAny', config.initialization_options.get_resolved(variables))
    }


class SessionViewProtocol(Protocol):

    @property
    def session(self) -> Session:
        ...

    @property
    def view(self) -> sublime.View:
        ...

    @property
    def listener(self) -> weakref.ref[AbstractViewListener]:
        ...

    @property
    def session_buffer(self) -> SessionBufferProtocol:
        ...

    @property
    def active_requests(self) -> dict[int, ActiveRequest]:
        ...

    def get_uri(self) -> DocumentUri | None:
        ...

    def get_language_id(self) -> str | None:
        ...

    def get_view_for_group(self, group: int) -> sublime.View | None:
        ...

    def on_capability_added_async(self, registration_id: str, capability_path: str, options: dict[str, Any]) -> None:
        ...

    def on_capability_removed_async(self, registration_id: str, capability_path: str) -> None:
        ...

    def has_capability_async(self, capability_path: str) -> bool:
        ...

    async def shutdown(self) -> list[Exception]:
        ...

    def present_diagnostics_async(self, is_view_visible: bool) -> None:
        ...

    def on_request_started_async(self, controller: RequestController, request: Request[Any, Any]) -> None:
        ...

    def on_request_finished_async(self, request_id: int) -> None:
        ...

    def on_request_progress(self, request_id: int, params: dict[str, Any]) -> None:
        ...

    def get_code_lenses_for_region(self, region: sublime.Region) -> list[Command]:
        ...

    def handle_code_lenses_async(self, code_lenses: list[ResolvedCodeLens]) -> None:
        ...

    def clear_code_lenses_async(self) -> None:
        ...

    def reset_show_definitions(self) -> None:
        ...

    def on_userprefs_changed_async(self) -> None:
        ...

    def on_color_scheme_changed(self) -> None:
        ...

    def get_request_flags(self) -> RequestFlags:
        ...


class SessionBufferProtocol(Protocol):

    def create_task(self, coro: Coroutine[object, object, T], *, name: str | None = None) -> asyncio.Task[T] | None:
        ...

    @property
    def session(self) -> Session:
        ...

    @property
    def session_views(self) -> WeakSet[SessionViewProtocol]:
        ...

    @property
    def diagnostics(self) -> list[tuple[Diagnostic, sublime.Region]]:
        ...

    @property
    def last_synced_version(self) -> int:
        ...

    def get_uri(self) -> str | None:
        ...

    def get_language_id(self) -> str | None:
        ...

    def get_view_in_group(self, group: int = ...) -> sublime.View:
        ...

    def register_capability_async(
        self,
        registration_id: str,
        capability_path: str,
        registration_path: str,
        options: dict[str, Any],
        suppress_requests: bool
    ) -> None:
        ...

    def unregister_capability_async(
        self,
        registration_id: str,
        capability_path: str,
        registration_path: str
    ) -> None:
        ...

    def get_capability(self, capability_path: str) -> Any | None:
        ...

    def has_capability(self, capability_path: str) -> bool:
        ...

    def on_userprefs_changed_async(self) -> None:
        ...

    def on_diagnostics_async(
        self, raw_diagnostics: list[Diagnostic], version: int | None, visible_session_views: set[SessionViewProtocol]
    ) -> None:
        ...

    def get_document_link_at_point(self, view: sublime.View, point: int) -> DocumentLink | None:
        ...

    def update_document_link(self, new_link: DocumentLink) -> None:
        ...

    async def do_semantic_tokens(self, view: sublime.View) -> None:
        ...

    def get_semantic_tokens(self) -> list[SemanticToken]:
        ...

    def on_color_scheme_changed(self, view: sublime.View) -> None:
        ...

    async def do_inlay_hints(self, view: sublime.View) -> None:
        ...

    def remove_inlay_hint_phantom(self, phantom_uuid: str) -> None:
        ...

    def remove_all_inlay_hints(self) -> None:
        ...

    async def do_document_diagnostic(
        self, view: sublime.View, version: int, *, forced_update: bool = ...
    ) -> None: ...

    def request_code_actions_async(
        self,
        view: sublime.View,
        region: sublime.Region,
        diagnostics: list[Diagnostic],
        kinds: list[str | CodeActionKind] | None = ...,
        trigger_kind: CodeActionTriggerKind = ...,
        *,
        progress: bool = False,
    ) -> Promise[list[Command | CodeAction] | Error | None]:
        ...

    async def request_code_actions(
        self,
        view: sublime.View,
        region: sublime.Region,
        diagnostics: list[Diagnostic],
        kinds: list[str | CodeActionKind] | None = ...,
        trigger_kind: CodeActionTriggerKind = ...
    ) -> list[Command | CodeAction] | Error | None:
        ...

    async def do_code_lenses(self, view: sublime.View) -> None:
        ...

    def set_pending_refresh(self, flags: RequestFlags) -> None:
        ...


class AbstractViewListener(ABC):

    TOTAL_ERRORS_AND_WARNINGS_STATUS_KEY = "lsp_total_errors_and_warnings"

    view = cast('sublime.View', None)
    hover_provider_count = 0
    lightbulb_color: str = ''

    @abstractmethod
    def session_async(self, capability: str, point: int | None = None) -> Session | None:
        raise NotImplementedError

    @abstractmethod
    def sessions_async(self, capability: str | None = None) -> list[Session]:
        raise NotImplementedError

    @abstractmethod
    def session_buffers_async(self, capability: str | None = None) -> list[SessionBufferProtocol]:
        raise NotImplementedError

    @abstractmethod
    def session_views_async(self) -> list[SessionViewProtocol]:
        raise NotImplementedError

    @abstractmethod
    async def purge_changes(self) -> list[BaseException | None]:
        raise NotImplementedError

    @deprecated("use AbstractViewListener.purge_changes instead")
    @abstractmethod
    def purge_changes_async(self) -> None:
        raise NotImplementedError

    @abstractmethod
    async def trigger_on_pre_save(self) -> list[BaseException | None]:
        raise NotImplementedError

    @abstractmethod
    def on_session_initialized_async(self, session: Session) -> None:
        raise NotImplementedError

    @abstractmethod
    def do_linked_editing_ranges_async(self) -> None:
        """Request the linked editing ranges at the caret, if linked editing is enabled and the view has focus."""
        raise NotImplementedError

    @abstractmethod
    async def on_session_shutdown(self, session: Session) -> list[Exception]:
        raise NotImplementedError

    @abstractmethod
    def get_diagnostics_async(
        self, location: sublime.Region | int, max_diagnostic_severity_level: int = DiagnosticSeverity.Hint
    ) -> list[tuple[SessionBufferProtocol, list[Diagnostic]]]:
        raise NotImplementedError

    @abstractmethod
    def on_diagnostics_updated_async(self, session_buffer: SessionBufferProtocol, is_view_visible: bool) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_language_id(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def get_uri(self) -> DocumentUri:
        raise NotImplementedError

    @overload
    async def do_signature_help(
        self,
        trigger_kind: Literal[SignatureHelpTriggerKind.TriggerCharacter],
        trigger_char: str
    ) -> None: ...

    @overload
    async def do_signature_help(
        self,
        trigger_kind: Literal[SignatureHelpTriggerKind.Invoked, SignatureHelpTriggerKind.ContentChange],
        trigger_char: None = None
    ) -> None: ...

    @abstractmethod
    async def do_signature_help(self, trigger_kind: SignatureHelpTriggerKind, trigger_char: str | None = None) -> None:
        raise NotImplementedError

    @abstractmethod
    def navigate_signature_help(self, forward: bool) -> None:
        raise NotImplementedError

    @abstractmethod
    def on_documentation_popup_toggle(self, *, opened: bool) -> None:
        raise NotImplementedError

    @abstractmethod
    def on_post_move_window_async(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_request_flags(self, session: Session) -> RequestFlags:
        raise NotImplementedError

    @abstractmethod
    def on_userprefs_changed_async(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def set_change_event_action(self, action: ChangeEventAction) -> None:
        raise NotImplementedError


class Logger(ABC):

    @abstractmethod
    def stderr_message(self, message: str) -> None:
        pass

    @abstractmethod
    def outgoing_response(self, request_id: int | str, params: Any) -> None:
        pass

    @abstractmethod
    def outgoing_error_response(self, request_id: int | str, error: Error) -> None:
        pass

    @abstractmethod
    def outgoing_request(self, request_id: int, method: str, params: Any) -> None:
        pass

    @abstractmethod
    def outgoing_notification(self, method: str, params: Any) -> None:
        pass

    @abstractmethod
    def incoming_response(self, request_id: int | str, params: Any, is_error: bool) -> None:
        pass

    @abstractmethod
    def incoming_request(self, request_id: int | str, method: str, params: Any) -> None:
        pass

    @abstractmethod
    def incoming_notification(self, method: str, params: Any, unhandled: bool) -> None:
        pass


class RequestController:
    """Controller for a pending request."""

    def __init__(self, req_id: int, session: Session) -> None:
        self._id = req_id
        self._weaksession = weakref.ref(session)

    def cancel(self) -> int | None:
        """Cancel this request. Return the request ID, or `None` if the request was already cancelled."""
        if self._id is not None:
            if session := self._weaksession():
                req_id = self._id
                self._id = None
                session.cancel_request(req_id)
                return req_id
        return None

    @property
    def id(self) -> int:
        """The request ID. If the request was cancelled, raises asyncio.CancelledError."""
        if self._id is not None:
            return self._id
        raise asyncio.CancelledError

    @property
    def cancelled(self) -> bool:
        """Whether the request was cancelled."""
        return self._id is None


class CancellableRequest(RequestController, Generic[R]):
    """A request that is in flight. The result can be awaited."""

    def __init__(self, future: asyncio.Future[R | Error], req_id: int, session: Session) -> None:
        """
        Create a new instance of this class.

        Instances should never be created manually. The factory method for creating these objects is Session.request.
        """
        super().__init__(req_id, session)
        self._future = future

    def add_done_callback(self, f: Callable[[asyncio.Future[R | Error]], object]) -> None:
        """Add a callback to be run when the request completes."""
        self._future.add_done_callback(f)

    async def _run(self) -> R | Error:
        try:
            return await self._future
        except asyncio.CancelledError:
            # When the await was cancelled by the user, cancel the request.
            self.cancel()
            # And then let the cancellation bubble up.
            raise

    def __await__(self) -> Generator[Any, None, R | Error]:
        """
        You can `await` the response of an in-flight request.
        However, note that immediately awaiting this object prevents you from ever canceling it.
        When the language server replies with an error, an object of type protocol.Error is returned.
        When the coroutine awaiting the request is cancelled (using task.cancel() or something similar),
        the request is cancelled as well and a `$/cancelRequest` notification is sent to the server in the background.
        """
        return self._run().__await__()


def print_to_status_bar(error: ResponseError) -> None:
    sublime.status_message(error["message"])


@dataclass
class _PendingRequest:
    """A request that awaits a response from the server."""

    request: Request[Any, Any]
    on_result: Callable[[Any], None]
    on_error: Callable[[ResponseError], None]
    sent: bool = False
    """Whether the payload of the request has been written to the transport."""
    middleware_task: asyncio.Task | None = None
    """The task that runs the request through the client request middlewares of plugins, if any."""


class _RegistrationData:

    __slots__ = ("registration_id", "capability_path", "registration_path", "options", "session_buffers", "selector")

    def __init__(
        self,
        registration_id: str,
        capability_path: str,
        registration_path: str,
        options: dict[str, Any]
    ) -> None:
        self.registration_id = registration_id
        self.registration_path = registration_path
        self.capability_path = capability_path
        document_selector = options.pop("documentSelector", None)
        if not isinstance(document_selector, list):
            document_selector = []
        self.selector = DocumentSelectorMatcher(document_selector)
        self.options = options
        self.session_buffers: WeakSet[SessionBufferProtocol] = WeakSet()

    def __del__(self) -> None:
        for sb in self.session_buffers:
            sb.unregister_capability_async(self.registration_id, self.capability_path, self.registration_path)

    def check_applicable(self, sb: SessionBufferProtocol, *, suppress_requests: bool = False) -> None:
        for sv in sb.session_views:
            if self.selector.matches(sv.view):
                self.session_buffers.add(sb)
                sb.register_capability_async(
                    self.registration_id, self.capability_path, self.registration_path, self.options, suppress_requests)
                return


# These prefixes should disambiguate common string generation techniques like UUID4.
_WORK_DONE_PROGRESS_PREFIX = "$ublime-work-done-progress-"
_PARTIAL_RESULT_PROGRESS_PREFIX = "$ublime-partial-result-progress-"

# How long to wait for the delete_file and delete_folder commands to remove a path.
_DELETE_TIMEOUT_MS = 1000
_DELETE_POLL_INTERVAL_MS = 10

# How long LspPlugin.on_transport_ready may take, in seconds.
ON_TRANSPORT_READY_TIMEOUT_SEC = 5


class Session(APIHandler, TransportCallbacks, TaskContainer):

    def __init__(self, manager: Manager, logger: Logger, workspace_folders: list[WorkspaceFolder],
                 config: ClientConfig, plugin_class: type[AbstractPlugin | LspPlugin] | None,
    ) -> None:
        self._transport: Transport | None = None
        self.working_directory: str | None = None
        self.request_id = 0  # Our request IDs are always integers.
        self._logger = logger
        self._pending_requests: dict[str | int, _PendingRequest] = {}
        self.config = config
        self.config_status_message = ''
        self.manager = weakref.ref(manager)
        self.window = manager.window
        self.capabilities = Capabilities()
        self.diagnostics = DiagnosticsStorage()
        self.diagnostics_result_ids: dict[tuple[DocumentUri, DiagnosticsIdentifier], str | None] = {}
        self.workspace_diagnostics_pending_responses: dict[DiagnosticsIdentifier, RequestController | None] = {}
        self._exiting = False
        self._end_requested = False
        self._transport_closed = False
        self._registrations: dict[str, _RegistrationData] = {}
        self._views_opened = 0
        self._variables: dict[str, str] = {}
        self._workspace_folders = workspace_folders
        self._session_views: WeakSet[SessionViewProtocol] = WeakSet()
        self._session_buffers: WeakSet[SessionBufferProtocol] = WeakSet()
        self._progress: dict[ProgressToken, WindowProgressReporter | None] = {}
        self._watcher_impl = get_file_watcher_implementation()
        self._static_file_watchers: list[FileWatcher] = []
        self._dynamic_file_watchers: dict[str, list[FileWatcher]] = {}
        self._plugin_class = plugin_class
        self._plugin: AbstractPlugin | LspPlugin | None = None
        self._status_messages: dict[str, str] = {}
        self._semantic_tokens_map = get_semantic_tokens_map(config.semantic_tokens)
        self._is_executing_refactoring_command = False
        self._logged_unsupported_commands: set[str] = set()
        self._maybe_end_task: asyncio.Task | None = None
        # TODO: Remove the below field when the deprecated methods
        # send_request_async/send_request/send_request_task/send_request_task_2 have been removed.
        self._threading_condition = threading.Condition()
        super().__init__()

    # TODO: Create an assurance that the API doesn't change here as it can be used by plugins.
    def get_workspace_folders(self) -> list[WorkspaceFolder]:
        return self._workspace_folders

    @property
    def plugin(self) -> AbstractPlugin | LspPlugin | None:
        return self._plugin

    @property
    def exiting(self) -> bool:
        return self._exiting

    @property
    def end_requested(self) -> bool:
        """Whether `end()` was called, so the server stopping afterwards is not a crash."""
        return self._end_requested

    # --- session view management --------------------------------------------------------------------------------------

    def register_session_view_async(self, sv: SessionViewProtocol) -> None:
        self._session_views.add(sv)
        self._views_opened += 1
        for status_key, message in self._status_messages.items():
            sv.view.set_status(status_key, message)

    async def unregister_session_view(self, sv: SessionViewProtocol) -> None:
        self._session_views.discard(sv)
        if self._session_views:
            return
        current_count = self._views_opened

        async def maybe_end() -> None:
            await asyncio.sleep(3)
            if self._views_opened == current_count:
                await self.end()
                self._maybe_end_task = None

        if self._exiting:
            # This means we're really ending, just return and let this object shutdown.
            return
        # If we're at this point, then we are certain the `end()` method isn't running. Maybe there is an existing
        # `maybe_end` task running, in which case, at this point, we are certain it's sleeping.
        if self._maybe_end_task:
            # Cancel the sleep.
            if self._maybe_end_task.cancel():
                try:
                    await self._maybe_end_task
                except asyncio.CancelledError:
                    pass
        # The maybe_end task is special. Inside of the `end()` method, we call `cancel_all_tasks()`. If this
        # maybe_end task is part of that task list, then it will itself also be cancelled, which we don't want.
        self._maybe_end_task = asyncio.create_task(maybe_end())

    def session_views_async(self) -> Generator[SessionViewProtocol, None, None]:
        """It is only safe to iterate over this in the asyncio thread."""
        yield from self._session_views

    def session_view_for_view_async(self, view: sublime.View) -> SessionViewProtocol | None:
        for sv in self.session_views_async():
            if sv.view == view:
                return sv
        return None

    def set_config_status_async(self, message: str) -> None:
        """
        Sets the message that is shown in parenthesis within the permanent language server status.

        :param message: The message
        """
        self.config_status_message = message.strip()
        self._redraw_config_status_async()

    def _redraw_config_status_async(self) -> None:
        for sv in self.session_views_async():
            self.config.set_view_status(sv.view, self.config_status_message)

    # --- session buffer management ------------------------------------------------------------------------------------

    def register_session_buffer_async(self, sb: SessionBufferProtocol) -> None:
        self._session_buffers.add(sb)
        for data in self._registrations.values():
            data.check_applicable(sb, suppress_requests=True)
        if (uri := sb.get_uri()) and (diagnostics := self.diagnostics.get_diagnostics_for_uri(uri)):
            self._publish_diagnostics_to_session_buffer_async(sb, diagnostics)

    def _publish_diagnostics_to_session_buffer_async(
        self, sb: SessionBufferProtocol, diagnostics: list[Diagnostic], version: int | None = None
    ) -> None:
        sb.on_diagnostics_async(diagnostics, version, self.visible_session_views())

    def unregister_session_buffer_async(self, sb: SessionBufferProtocol) -> None:
        self._session_buffers.discard(sb)

    def session_buffers_async(self) -> Generator[SessionBufferProtocol, None, None]:
        """It is only safe to iterate over this in the asyncio thread."""
        yield from self._session_buffers

    def get_session_buffer_for_uri_async(self, uri: DocumentUri) -> SessionBufferProtocol | None:
        scheme, path = parse_uri(uri)
        if scheme == "file":

            def compare_by_samefile(sb: SessionBufferProtocol | None) -> bool:
                if not sb:
                    return False
                candidate = sb.get_uri()
                if not isinstance(candidate, str):
                    return False
                candidate_scheme, candidate_path = parse_uri(candidate)
                if candidate_scheme != "file":
                    return False
                if path == candidate_path:
                    return True
                try:
                    return os.path.samefile(path, candidate_path)
                except FileNotFoundError:
                    return False

            predicate = compare_by_samefile
        else:

            def compare_by_string(sb: SessionBufferProtocol | None) -> bool:
                return sb.get_uri() == path if sb else False

            predicate = compare_by_string
        return next(filter(predicate, self.session_buffers_async()), None)

    # --- capability observers -----------------------------------------------------------------------------------------

    def has_capability(self, capability: str, *, check_views: bool = False) -> bool:
        """
        Check whether this `Session` has the given `capability`. If `check_views` is set to `True`, this includes
        capabilities from dynamic registration restricted to certain views if at least one such view is open and matches
        the corresponding `DocumentSelector`.
        """
        value = self.get_capability(capability)
        if value is not False and value is not None:
            return True
        if check_views:
            return any(sb.has_capability(capability) for sb in self.session_buffers_async())
        return False

    def get_capability(self, capability: str, default: Any = None) -> Any:
        if self.config.is_disabled_capability(capability):
            return default
        return self.capabilities.get(capability, default)

    def should_notify_did_open(self) -> bool:
        return self.capabilities.should_notify_did_open()

    def text_sync_kind(self) -> TextDocumentSyncKind:
        return self.capabilities.text_sync_kind()

    def should_notify_did_change_configuration(self) -> bool:
        return self.capabilities.should_notify_did_change_configuration()

    def should_notify_did_change_workspace_folders(self) -> bool:
        return self.capabilities.should_notify_did_change_workspace_folders()

    def should_notify_will_save(self) -> bool:
        return self.capabilities.should_notify_will_save()

    def should_notify_did_save(self) -> tuple[bool, bool]:
        return self.capabilities.should_notify_did_save()

    def should_notify_did_close(self) -> bool:
        return self.capabilities.should_notify_did_close()

    # --- FileWatcherProtocol ------------------------------------------------------------------------------------------

    def on_file_event_async(self, events: list[FileWatcherEvent]) -> None:
        changes: list[FileEvent] = []
        for event in events:
            event_type, filepath = event
            changes.append({
                'uri': filename_to_uri(filepath),
                'type': file_watcher_event_type_to_lsp_file_change_type(event_type),
            })
        self.send_notification(Notification.didChangeWatchedFiles({'changes': changes}))

    # --- misc methods -------------------------------------------------------------------------------------------------

    def on_userprefs_changed_async(self) -> None:
        self._redraw_config_status_async()
        for sb in self.session_buffers_async():
            sb.on_userprefs_changed_async()

    def markdown_language_id_to_st_syntax_map(self) -> MarkdownLangMap | None:
        if self.config.resolved_markdown_language_map is not None:
            return self.config.resolved_markdown_language_map
        if isinstance(self._plugin, AbstractPlugin):
            return self._plugin.markdown_language_id_to_st_syntax_map()
        return None

    def handles_path(self, file_path: str | None, inside_workspace: bool) -> bool:
        if self._supports_workspace_folders():
            # A workspace-aware language server handles any path, both inside and outside the workspaces.
            return True
        # buffer views or URI views
        if not file_path:
            return True
        # If we end up here then the language server is workspace-unaware. This means there can be more than one
        # language server with the same config name. So we have to actually do the subpath checks.
        if not self._workspace_folders or not inside_workspace:
            return True
        for folder in self._workspace_folders:
            if is_subpath_of(file_path, folder.path):
                return True
        return False

    def update_folders(self, folders: list[WorkspaceFolder]) -> None:
        if self.should_notify_did_change_workspace_folders():
            added, removed = diff(self._workspace_folders, folders)
            if added or removed:
                params: DidChangeWorkspaceFoldersParams = {
                    "event": {
                        "added": [a.to_lsp() for a in added],
                        "removed": [r.to_lsp() for r in removed]
                    }
                }
                self.send_notification(Notification.didChangeWorkspaceFolders(params))
        if self._supports_workspace_folders():
            self._workspace_folders = folders
        else:
            self._workspace_folders = folders[:1]

    async def initialize(
        self,
        variables: dict[str, str],
        working_directory: str | None,
        transport: Transport
    ) -> InitializeResult | Error:
        try:
            return await self._initialize_impl(variables, working_directory, transport)
        except:
            self._end_requested = True
            exit_code, ex1 = await transport.close()
            try:
                await self.on_transport_close(exit_code or 0, ex1)
            except Exception as ex2:
                exception_log(f"{self.config.name}: cleanup after failed initialization failed", ex2)
            raise

    async def _initialize_impl(
        self,
        variables: dict[str, str],
        working_directory: str | None,
        transport: Transport
    ) -> InitializeResult | Error:
        self.working_directory = working_directory
        self._variables = variables
        self._transport = transport
        if self._plugin_class and issubclass(self._plugin_class, LspPlugin):
            self._plugin = self._plugin_class(weakref.ref(self))
            try:
                # The read loop of the transport is not started yet, so the plugin has exclusive access to the streams.
                context = OnTransportReadyContext(reader=transport.reader, writer=transport.writer)
                await asyncio.wait_for(self._plugin.on_transport_ready(context), timeout=ON_TRANSPORT_READY_TIMEOUT_SEC)
            except asyncio.TimeoutError as ex:
                raise TimeoutError(
                    f"on_transport_ready did not finish in time ({ON_TRANSPORT_READY_TIMEOUT_SEC} seconds)"
                ) from ex
        self._transport.start()
        params = get_initialize_params(variables, self._workspace_folders, self.config)
        result = await self.request(Request.initialize(params))
        if isinstance(result, Error):
            await self.end()
            return result
        capabilities = result['capabilities']
        self.capabilities.assign(capabilities)
        if self._workspace_folders and not self._supports_workspace_folders():
            self._workspace_folders = self._workspace_folders[:1]
        if diagnostic_options := capabilities.get('diagnosticProvider'):
            self.diagnostics.register_provider(diagnostic_options.get('id'), diagnostic_options)
        if self._plugin_class:
            # We've missed calling the "on_server_response_async" API as plugin was not created yet.
            # Handle it now and use fake request ID since it shouldn't matter.
            if issubclass(self._plugin_class, AbstractPlugin):
                self._plugin = self._plugin_class(weakref.ref(self))
                self._plugin.on_server_response_async('initialize', Response(-1, result))
        await self.notify(Notification.initialized())
        if self._plugin and isinstance(self._plugin, LspPlugin):
            self._plugin.on_initialized_async()
            await self._plugin.on_initialized()
        self._maybe_send_did_change_configuration()
        if execute_commands := self.get_capability('executeCommandProvider.commands'):
            debug(f"{self.config.name}: Supported execute commands: {execute_commands}")
        if code_action_kinds := self.get_capability('codeActionProvider.codeActionKinds'):
            debug(f'{self.config.name}: Supported code action kinds: {code_action_kinds}')
        if semantic_token_types := self.get_capability('semanticTokensProvider.legend.tokenTypes'):
            debug(f'{self.config.name}: Supported semantic token types: {semantic_token_types}')
        if semantic_token_modifiers := self.get_capability('semanticTokensProvider.legend.tokenModifiers'):
            debug(f'{self.config.name}: Supported semantic token modifiers: {semantic_token_modifiers}')
        if self._watcher_impl:
            config = self.config.file_watcher
            if patterns := config.get('patterns'):
                events = config.get('events') or ['create', 'change', 'delete']
                for folder in self.get_workspace_folders():
                    ignores = config.get('ignores') or self._get_global_ignore_globs(folder.path)
                    watcher = self._watcher_impl.create(folder.path, patterns, events, ignores, self)
                    self._static_file_watchers.append(watcher)
        asyncio.get_running_loop().call_soon(self.do_workspace_diagnostics_async)
        return result

    def _get_global_ignore_globs(self, root_path: str) -> list[str]:
        folder_exclude_patterns = cast('list[str]', globalprefs().get('folder_exclude_patterns'))
        folder_excludes = [
            sublime_pattern_to_glob(pattern, is_directory_pattern=True, root_path=root_path)
            for pattern in folder_exclude_patterns
        ]
        file_exclude_patterns = cast('list[str]', globalprefs().get('file_exclude_patterns'))
        file_excludes = [
            sublime_pattern_to_glob(pattern, is_directory_pattern=False, root_path=root_path)
            for pattern in file_exclude_patterns
        ]
        return folder_excludes + file_excludes + ['**/node_modules/**']

    def on_stderr_message(self, message: str) -> None:
        if mgr := self.manager():
            mgr.handle_stderr_log(self.config.name, message)
        self._logger.stderr_message(message)

    def _supports_workspace_folders(self) -> bool:
        return self.has_capability("workspace.workspaceFolders.supported")

    def _maybe_send_did_change_configuration(self) -> None:
        if self.config.settings:
            self.send_notification(Notification("workspace/didChangeConfiguration", {
                "settings": self._get_resolved_settings()
            }))

    def _get_resolved_settings(self) -> dict[str, Any]:
        if isinstance(self._plugin, AbstractPlugin):
            self._plugin.on_settings_changed(self.config.settings)
        return self.config.settings.get_resolved(self._variables)

    async def run_command(
        self,
        command: ExecuteCommandParams,
        *,
        progress: bool = False,
        view: sublime.View | None = None,
        is_refactoring: bool = False,
    ) -> LSPAny | Error:
        """Run a [command](https://microsoft.github.io/language-server-protocol/specifications/specification-current/#workspace_executeCommand) from the asyncio thread."""  # ruff: ignore[line-too-long]
        command_name = command['command']
        if self._plugin:
            if isinstance(self._plugin, LspPlugin):
                if command_handler := self._plugin.get_command_handler(command_name):
                    return await command_handler(command.get('arguments'))
            else:
                task: PackagedTask[LSPAny | Error | None] = Promise.packaged_task()
                promise, resolve = task
                if self._plugin.on_pre_server_command(command, lambda: resolve(None)):
                    return cast("LSPAny", await promise)
                promise.resolve(None)
        # Handle VSCode-specific command for triggering AC/sighelp
        if command_name == "editor.action.triggerSuggest" and view:
            # Triggered from set_timeout as suggestions popup doesn't trigger otherwise.
            sublime.set_timeout(lambda: view.run_command("auto_complete"))
            return None
        if command_name == "editor.action.triggerParameterHints" and view:
            session_view = self.session_view_for_view_async(view)
            if not session_view:
                return None
            listener = session_view.listener()
            if not listener:
                return None
            await listener.do_signature_help(SignatureHelpTriggerKind.Invoked)
            return None
        # Handle VSCode-specific command which is often used for "References" code lenses
        if command_name == "editor.action.showReferences" and view:
            if (arguments := command.get('arguments')) and len(arguments) == 3:
                if references := cast('list[Location] | list[LocationLink]', arguments[2]):
                    if len(references) == 1:
                        await self.open_location(references[0])
                    else:
                        view_uri = uri_from_view(view)

                        def sort_key(location: Location | LocationLink) -> tuple[bool, DocumentUri, TextPosition]:
                            uri, r = get_uri_and_range_from_location(location)
                            return (normalize_uri(uri) != view_uri, uri, TextPosition.from_lsp(r['start']))

                        locations = cast('list[Location] | list[LocationLink]', sorted(references, key=sort_key))
                        LocationPicker(view, self, locations, side_by_side=False)
            return None
        future = self.request(Request.executeCommand(command, progress=progress))
        if is_refactoring:
            self._is_executing_refactoring_command = True
            try:
                return await future
            finally:
                self._is_executing_refactoring_command = False
        return await future

    @deprecated("use Session.run_command instead")
    def execute_command(
        self,
        command: ExecuteCommandParams,
        *,
        progress: bool = False,
        view: sublime.View | None = None,
        is_refactoring: bool = False,
    ) -> Promise[LSPAny | Error]:
        return self.create_task_and_wrap_in_promise(
            self.run_command(command, progress=progress, view=view, is_refactoring=is_refactoring)
        )

    def check_log_unsupported_command(self, command: str) -> None:
        if userprefs().log_debug and command not in self._logged_unsupported_commands:
            self._logged_unsupported_commands.add(command)
            debug(f'{self.config.name}: unsupported command: {command}')

    async def run_code_action(
        self, code_action: Command | CodeAction, progress: bool, view: sublime.View | None = None
    ) -> LSPAny | Error:
        command = code_action.get("command")
        if isinstance(command, str):
            code_action = cast('Command', code_action)
            # This is actually a command.
            command_params: ExecuteCommandParams = {'command': command}
            arguments = code_action.get('arguments', None)
            if isinstance(arguments, list):
                command_params['arguments'] = arguments
            is_refactoring = kind_contains_other_kind(CodeActionKind.Refactor, code_action.get('kind', ''))
            return await self.run_command(
                command_params, progress=progress, view=view, is_refactoring=is_refactoring
            )
        # At this point it cannot be a command anymore, it has to be a proper code action.
        # A code action can have an edit and/or command. Note that it can have *both*. In case both are present, we
        # must apply the edits before running the command.
        code_action = cast('CodeAction', code_action)
        code_action_or_error = await self._maybe_resolve_code_action(code_action, view)
        if isinstance(code_action_or_error, Error):
            return code_action_or_error
        return await self._apply_code_action(code_action_or_error, view)

    async def open_uri(
        self,
        uri: DocumentUri,
        r: Range | None = None,
        flags: sublime.NewFileFlags = sublime.NewFileFlags.NONE,
        group: int = -1
    ) -> sublime.View | Literal[False] | None:
        """
        Try to open a URI.

        - If the URI has the file: scheme, opens the file in a tab.
        - Otherwise, if the URI has the res: scheme, opens the Sublime resource file in a tab.
        - Otherwise, if the URI has the untitled: scheme, opens a scratch tab.
        - Otherwise, if the URI has a scheme supported by the language server, then asks the language server for the
          content.
        - Otherwise, if there's a plugin attached, delegates to the plugin.
        - If the plugin cannot handle the scheme, or an error occurred, returns the literal False.
        """
        scheme, _ = parse_uri(uri)
        if scheme == 'file':
            return await self._open_file_uri(uri, r, flags, group)
        # Try to find a pre-existing session-buffer
        if sb := self.get_session_buffer_for_uri_async(uri):
            view = sb.get_view_in_group(group)
            self.window.focus_view(view)
            if r:
                center_selection(view, r)
            return view
        if scheme == 'res':
            return await self._open_res_uri(uri, r, group)
        if scheme == 'untitled':  # VSCode specific URI scheme for unsaved buffers

            def open_untitled_buffer(flags: sublime.NewFileFlags) -> sublime.View:
                flags &= sublime.NewFileFlags.TRANSIENT | sublime.NewFileFlags.ADD_TO_SELECTION
                if name := uri[len('untitled:'):]:
                    # Check if there is a pre-existing unsaved buffer with the given name
                    for view in self.window.views():
                        if view.file_name() is None and view.name() == name:
                            self.window.focus_view(view)
                            return view
                    view = self.window.new_file(flags)
                    view.set_scratch(True)
                    view.set_name(name)
                    return view
                view = self.window.new_file(flags)
                view.set_scratch(True)
                return view

            return await run_on_main_thread(open_untitled_buffer, flags)
        if scheme in self.get_capability('workspace.textDocumentContent.schemes', []):
            title = urlparse(uri).path.split('/')[-1]
            response: TextDocumentContentResult | Error = await self.request(
                Request('workspace/textDocumentContent', {'uri': uri})
            )
            if isinstance(response, Error):
                # TODO: Handle error.
                return False
            content = response['text'].replace('\r', '')
            syntax = self.config.syntax_map.get(parse_uri(uri)[0])
            if not syntax:
                # Try to derive the syntax from path segment of the URI or from first content line
                syntax_obj = sublime.find_syntax_for_file(title, first_line=content.partition('\n')[0])
                syntax = syntax_obj.path if syntax_obj else ''
            return self._on_view_for_uri_opened(
                await self._open_scratch_buffer(title, content, syntax, flags, group), uri, r
            )
        # There is no pre-existing session-buffer, so we have to go through the plugin's URI handler.
        if self._plugin:
            if isinstance(self._plugin, LspPlugin):
                if handler := self._plugin.get_uri_handler(scheme):
                    sheet = await handler(uri, flags)
                    return self._on_sheet_for_uri_opened(sheet, uri, r)
            else:
                return await self._open_uri_with_plugin(self._plugin, uri, r, flags, group)
        return False

    async def _open_file_uri(
        self,
        uri: DocumentUri,
        r: Range | None = None,
        flags: sublime.NewFileFlags = sublime.NewFileFlags.NONE,
        group: int = -1
    ) -> sublime.View | None:
        view = await open_file(self.window, uri, flags, group)
        # Note: opening a JPEG/PNG returns a sublime.View, but view.is_valid() returns False in that case.
        if view and r and view.is_valid():
            center_selection(view, r)
        return view

    async def _open_res_uri(
        self,
        uri: DocumentUri,
        r: Range | None = None,
        group: int = -1
    ) -> sublime.View | None:

        def continue_on_main_thread() -> sublime.View | None:
            view = open_resource(self.window, uri, group)
            if view and r:
                sublime.set_timeout(partial(center_selection, view, r))
            return view

        return await run_on_main_thread(continue_on_main_thread)

    async def _open_uri_with_plugin(
        self,
        plugin: AbstractPlugin,
        uri: DocumentUri,
        r: Range | None,
        flags: sublime.NewFileFlags,
        group: int,
    ) -> sublime.View | Literal[False] | None:
        # I cannot type-hint an unpacked tuple
        pair: PackagedTask[tuple[str, str, str]] = Promise.packaged_task()
        promise, resolve = pair
        # It'd be nice to have automatic tuple unpacking continuations
        callback = lambda a, b, c: resolve((a or 'untitled', b, c))  # ruff: ignore[lambda-assignment]
        if plugin.on_open_uri_async(uri, callback):
            title, content, syntax = await promise
            view = await self._open_scratch_buffer(title, content, syntax, flags, group)
            return self._on_view_for_uri_opened(view, uri, r)
        # resolve unused promise
        resolve(('', '', ''))
        return False

    def open_scratch_buffer(
        self,
        title: str,
        content: str,
        syntax: str,
        flags: sublime.NewFileFlags = sublime.NewFileFlags.NONE,
        group: int = -1,
    ) -> Promise[sublime.View]:
        """
        Open a read-only scratch buffer with the given content.

        The returned Promise can be awaited or chained with `.then()` (for backwards-compatibility).
        """
        return self.create_task_and_wrap_in_compat_promise(
            self._open_scratch_buffer(title, content, syntax, flags, group))

    async def _open_scratch_buffer(
        self,
        title: str,
        content: str,
        syntax: str,
        flags: sublime.NewFileFlags = sublime.NewFileFlags.NONE,
        group: int = -1,
    ) -> sublime.View:

        def continue_on_main_thread() -> sublime.View:
            if group > -1:
                self.window.focus_group(group)
            view = self.window.new_file(syntax=syntax, flags=flags)
            # Note: the __init__ of ViewEventListeners is invoked in the next UI frame, so we can fill in the
            # settings object here at our leisure.
            view.set_scratch(True)
            view.set_name(title)
            view.run_command("append", {"characters": content})
            view.set_read_only(True)
            return view

        return await run_on_main_thread(continue_on_main_thread)

    def _on_sheet_for_uri_opened(
        self, sheet: sublime.Sheet | None, uri: DocumentUri, r: Range | None
    ) -> sublime.View | None:
        return self._on_view_for_uri_opened(view, uri, r) if sheet and (view := sheet.view()) else None

    def _on_view_for_uri_opened(self, view: sublime.View, uri: DocumentUri, r: Range | None) -> sublime.View:
        uri_no_fragment = urldefrag(uri).url
        view.settings().set('lsp_uri', uri_no_fragment)
        if r:
            center_selection(view, r)
        return view

    async def open_location(
        self,
        location: Location | LocationLink,
        flags: sublime.NewFileFlags = sublime.NewFileFlags.NONE,
        group: int = -1
    ) -> sublime.View | Literal[False] | None:
        uri, r = get_uri_and_range_from_location(location)
        return await self.open_uri(uri, r, flags, group)

    @deprecated("use Session.open_uri instead")
    def open_uri_async(
        self,
        uri: DocumentUri,
        r: Range | None = None,
        flags: sublime.NewFileFlags = sublime.NewFileFlags.NONE,
        group: int = -1
    ) -> Promise[sublime.View | None]:

        async def do() -> sublime.View | None:
            return await self.open_uri(uri, r, flags, group) or None

        return self.create_task_and_wrap_in_compat_promise(do())

    async def open_externally(self, uri: DocumentUri | str) -> bool:
        """
        Open a URI or a file path with the default application of the OS.

        Returns whether the URI was opened successfully. Note that this currently blocks the event loop until the OS
        command that opens the URI returns.
        """
        return open_externally(uri)

    @deprecated("use Session.open_location instead")
    def open_location_async(
        self,
        location: Location | LocationLink,
        flags: sublime.NewFileFlags = sublime.NewFileFlags.NONE,
        group: int = -1
    ) -> Promise[sublime.View | None]:

        async def do() -> sublime.View | None:
            return await self.open_location(location, flags, group) or None

        return self.create_task_and_wrap_in_compat_promise(do())

    async def notify_plugin_on_session_buffer_change(self, session_buffer: SessionBufferProtocol) -> None:
        if not self._plugin:
            return
        if isinstance(self._plugin, LspPlugin):
            self._plugin.on_text_changed_async(session_buffer)
            await self._plugin.on_text_changed(session_buffer)
        else:
            self._plugin.on_session_buffer_changed_async(session_buffer)

    async def _maybe_resolve_code_action(
        self, code_action: CodeAction, view: sublime.View | None
    ) -> CodeAction | Error:
        if "edit" not in code_action:
            has_capability = self.has_capability("codeActionProvider.resolveProvider")
            if not has_capability and view:
                if session_view := self.session_view_for_view_async(view):
                    has_capability = session_view.has_capability_async("codeActionProvider.resolveProvider")
            if has_capability:
                # We must first resolve the command and edit properties, because they can potentially be absent.
                return await self.request(Request("codeAction/resolve", code_action))
        return code_action

    async def _apply_code_action(self, code_action: CodeAction | None, view: sublime.View | None) -> None:
        if not code_action:
            return
        title = code_action['title']
        edit = code_action.get("edit")
        is_refactoring = kind_contains_other_kind(CodeActionKind.Refactor, code_action.get('kind', ''))
        if edit:
            await self.apply_workspace_edit(edit, label=title, is_refactoring=is_refactoring)
        if command := code_action.get("command"):
            execute_command: ExecuteCommandParams = {
                "command": command["command"],
            }
            arguments = command.get("arguments")
            if arguments is not None:
                execute_command['arguments'] = arguments
            await self.run_command(execute_command, progress=False, view=view, is_refactoring=is_refactoring)

    async def apply_document_changes(
        self,
        document_changes: list[TextDocumentEdit | CreateFile | RenameFile | DeleteFile],
        change_annotations: dict[ChangeAnnotationIdentifier, ChangeAnnotation],
        *,
        label: str | None = None,
        is_refactoring: bool = False,
    ) -> tuple[ApplyWorkspaceEditResult, WorkspaceEditSummary]:
        created_files: list[FileCreate] = []
        renamed_files: list[FileRename] = []
        deleted_files: list[FileDelete] = []
        deleted_folders: list[FileDelete] = []
        edited_files: set[DocumentUri] = set()
        total_changes_in_edited_files = 0
        active_sheet = self.window.active_sheet()
        selected_sheets = self.window.selected_sheets()
        auto_save = userprefs().refactoring_auto_save if is_refactoring else 'never'
        result: ApplyWorkspaceEditResult = {'applied': True}

        def failure(failure_reason: str, index: int) -> ApplyWorkspaceEditResult:
            printf(f'Error while applying WorkspaceEdit: {failure_reason}')
            return {'applied': False, 'failureReason': failure_reason, 'failedChange': index}

        async def apply_text_document_edit(
            view: sublime.View | Literal[False] | None,
            uri: DocumentUri,
            edits: list[TextEdit | AnnotatedTextEdit | SnippetTextEdit],
            version: int | None,
            view_state_actions: ViewStateActions
        ) -> str | None:
            if not view:
                return f'Failed to open URI {uri}'
            if version is not None and version != (change_count := view.change_count()):
                return f'Document version for URI {uri} is {change_count}, but required {version}'
            for edit in edits:
                # Use more specific label for this particular TextDocumentEdit if available
                if annotation_id := edit.get('annotationId'):
                    edit_label = change_annotations[annotation_id]['label']
                    break
            else:
                edit_label = label
            view.run_command('lsp_apply_text_document_edit', {'edits': edits, 'label': edit_label})
            nonlocal total_changes_in_edited_files
            total_changes_in_edited_files += len(edits)
            edited_files.add(uri)
            if view and view_state_actions:
                await self._set_view_state(view_state_actions, view)
            return None

        def create_file(path: str) -> str | None:
            try:
                Path(path).open('x', encoding='utf-8').close()
            except (FileExistsError, OSError) as ex:
                return str(ex)
            created_files.append({'uri': filename_to_uri(path)})
            return None

        def rename_file(old_path: str, new_path: str) -> str | None:
            view = self.window.find_open_file(old_path) if os.path.isfile(old_path) else None
            try:
                Path(old_path).rename(new_path)
            except (FileExistsError, IsADirectoryError, NotADirectoryError, OSError) as ex:
                return str(ex)
            old_uri = filename_to_uri(old_path)
            new_uri = filename_to_uri(new_path)
            if view:
                view.retarget(new_path)
                view.settings().set('lsp_uri', new_uri)
            renamed_files.append({'oldUri': old_uri, 'newUri': new_uri})
            return None

        async def wait_for_path_deletion(path: str) -> str | None:
            # The delete commands run asynchronously and do not report an error. For example, ST 4215+ does not move
            # a path to the recycle bin if the path is on a different file system than the home directory.
            attempts = 0
            while os.path.exists(path) and attempts < _DELETE_TIMEOUT_MS // _DELETE_POLL_INTERVAL_MS:  # ruff: ignore[blocking-path-call-in-async-function]
                await asyncio.sleep(_DELETE_POLL_INTERVAL_MS / 1000)
                attempts += 1
            if os.path.exists(path):  # ruff: ignore[blocking-path-call-in-async-function]
                return f'Failed to move {path} to the recycle bin'
            return None

        async def delete_file(path: str) -> str | None:
            # The delete_file command moves the given files into the recycle bin
            self.window.run_command('delete_file', {'files': [path], 'prompt': False})
            # TODO: ideally we'd have a callback for 'delete_file'
            return await wait_for_path_deletion(path)

        async def delete_folder(path: str) -> str | None:
            # The delete_folder command moves the given folders into the recycle bin
            self.window.run_command('delete_folder', {'dirs': [path], 'prompt': False})
            # TODO: ideally we'd have a callback for 'delete_folder'
            return await wait_for_path_deletion(path)

        index = 0
        try:
            for index, document_change in enumerate(document_changes):
                if is_text_document_edit(document_change):
                    text_document = document_change['textDocument']
                    uri = text_document['uri']
                    version = text_document['version']
                    edits = document_change['edits']
                    view_state_actions = self._get_view_state_actions(uri, auto_save)
                    view = await self.open_uri(uri)
                    if failure_reason := await apply_text_document_edit(view, uri, edits, version, view_state_actions):
                        result = failure(failure_reason, index)
                        break
                elif is_create_file(document_change):
                    uri = document_change['uri']
                    options = document_change.get('options', {})
                    scheme, path = parse_uri(uri)
                    if scheme != 'file':
                        result = failure(f'CreateFile not supported for URI {uri}', index)
                        break
                    if os.path.isfile(path):  # ruff: ignore[blocking-path-call-in-async-function]
                        if options.get('overwrite'):
                            if failure_reason := await delete_file(path):
                                result = failure(failure_reason, index)
                                break
                            if failure_reason := create_file(path):
                                result = failure(failure_reason, index)
                                break
                            continue
                        if options.get('ignoreIfExists'):
                            continue
                        result = failure(f'CreateFile failed because a file already exists at target {uri}', index)
                        break
                    if os.path.isdir(path):  # ruff: ignore[blocking-path-call-in-async-function]
                        # Don't allow to overwrite entire folders, even if the CreateFileOptions.overwrite flag is set
                        result = failure(f'CreateFile failed because a folder already exists at target {uri}', index)
                        break
                    if failure_reason := create_file(path):
                        result = failure(failure_reason, index)
                        break
                elif is_rename_file(document_change):
                    old_uri = document_change['oldUri']
                    new_uri = document_change['newUri']
                    options = document_change.get('options', {})
                    old_scheme, old_path = parse_uri(old_uri)
                    if old_scheme != 'file':
                        result = failure(f'RenameFile not supported for URI {old_uri}', index)
                        break
                    if not os.path.exists(old_path):  # ruff: ignore[blocking-path-call-in-async-function]
                        result = failure(f'RenameFile failed because {old_uri} does not exist', index)
                        break
                    new_scheme, new_path = parse_uri(new_uri)
                    if new_scheme != 'file':
                        result = failure(f'RenameFile not supported for URI {new_uri}', index)
                        break
                    if os.path.isfile(new_path):  # ruff: ignore[blocking-path-call-in-async-function]
                        if options.get('overwrite') and os.path.isfile(old_path):  # ruff: ignore[blocking-path-call-in-async-function]
                            if failure_reason := await delete_file(new_path):
                                result = failure(failure_reason, index)
                                break
                            if failure_reason := rename_file(old_path, new_path):
                                result = failure(failure_reason, index)
                                break
                            continue
                        if options.get('ignoreIfExists'):
                            continue
                        result = failure(f'RenameFile failed because target {new_uri} already exists', index)
                        break
                    if os.path.isdir(new_path):  # ruff: ignore[blocking-path-call-in-async-function]
                        # Don't allow to overwrite entire folders, even if the CreateFileOptions.overwrite flag is set
                        result = failure(f'RenameFile failed because target {new_uri} already exists', index)
                        break
                    if failure_reason := rename_file(old_path, new_path):
                        result = failure(failure_reason, index)
                        break
                elif is_delete_file(document_change):
                    uri = document_change['uri']
                    options = document_change.get('options', {})
                    scheme, path = parse_uri(uri)
                    if scheme != 'file':
                        result = failure(f'DeleteFile not supported for URI {uri}', index)
                        break
                    if os.path.isfile(path):  # ruff: ignore[blocking-path-call-in-async-function]
                        if failure_reason := await delete_file(path):
                            result = failure(failure_reason, index)
                            break
                        deleted_files.append({'uri': uri})
                        continue
                    if os.path.isdir(path):  # ruff: ignore[blocking-path-call-in-async-function]
                        if os.listdir(path) and not options.get('recursive'):
                            result = failure(f'DeleteFile failed because folder {uri} is not empty', index)
                            break
                        if failure_reason := await delete_folder(path):
                            result = failure(failure_reason, index)
                            break
                        deleted_folders.append({'uri': uri})
                        continue
                    if options.get('ignoreIfNotExists'):
                        continue
                    result = failure(f'DeleteFile failed because {uri} does not exist', index)
                    break
                else:
                    result = failure('Unknown document change type', index)
                    break
        except Exception as ex:
            result = failure(str(ex), index)
        self._set_selected_sheets(selected_sheets)
        self._set_focused_sheet(active_sheet)
        self._notify_after_resource_operations(created_files, renamed_files, deleted_files + deleted_folders)
        summary: WorkspaceEditSummary = {
            'total_changes': total_changes_in_edited_files,
            'edited_files': len(edited_files),
            'created_files': len(created_files),
            'renamed_files': len(renamed_files),
            'deleted_files': len(deleted_files),
            'deleted_folders': len(deleted_folders)
        }
        return result, summary

    async def apply_workspace_edit(
        self, edit: WorkspaceEdit, *, label: str | None = None, is_refactoring: bool = False
    ) -> tuple[ApplyWorkspaceEditResult, WorkspaceEditSummary]:
        """
        Apply a WorkspaceEdit.

        Returns the ApplyWorkspaceEditResult and a summary of the changes in the WorkspaceEdit.
        """
        document_changes = edit.get('documentChanges', [])
        if not document_changes:
            document_changes.extend([
                cast('TextDocumentEdit', {'textDocument': {'uri': uri, 'version': None}, 'edits': edits})
                for uri, edits in edit.get('changes', {}).items()
            ])
        change_annotations = edit.get('changeAnnotations', {})
        return await self.apply_document_changes(
            document_changes,
            change_annotations,
            label=label,
            is_refactoring=is_refactoring or self._is_executing_refactoring_command
        )

    @deprecated("use Session.apply_workspace_edit instead")
    def apply_workspace_edit_async(
        self, edit: WorkspaceEdit, *, label: str | None = None, is_refactoring: bool = False
    ) -> Promise[tuple[ApplyWorkspaceEditResult, WorkspaceEditSummary]]:

        def ignore_exception(
            x: tuple[ApplyWorkspaceEditResult, WorkspaceEditSummary] | BaseException,
        ) -> tuple[ApplyWorkspaceEditResult, WorkspaceEditSummary]:
            if isinstance(x, BaseException):
                return {"applied": False}, {"created_files": 0, "edited_files": 0, "total_changes": 0}
            return x

        return self.create_task_and_wrap_in_promise(
            self.apply_workspace_edit(edit, label=label, is_refactoring=is_refactoring)
        ).then(ignore_exception)

    def _get_view_state_actions(self, uri: DocumentUri, auto_save: str) -> ViewStateActions:
        """
        Determine the required actions for a view after applying a WorkspaceEdit, depending on the
        "refactoring_auto_save" user setting. Returns a bitwise combination of ViewStateActions.Save and
        ViewStateActions.Close, or 0 if no action is necessary.
        """
        if auto_save == 'never':
            return ViewStateActions.NONE  # Never save or close automatically
        scheme, filepath = parse_uri(uri)
        if scheme != 'file':
            return ViewStateActions.NONE  # Can't save or close unsafed buffers (and other schemes) without user dialog
        if view := self.window.find_open_file(filepath):
            is_opened = True
            is_dirty = view.is_dirty()
        else:
            is_opened = False
            is_dirty = False
        actions = ViewStateActions.NONE
        if auto_save == 'always':
            actions |= ViewStateActions.SAVE  # Always save
            if not is_opened:
                actions |= ViewStateActions.CLOSE  # Close if file was previously closed
        elif auto_save == 'preserve':
            if not is_dirty:
                actions |= ViewStateActions.SAVE  # Only save if file didn't have unsaved changes
            if not is_opened:
                actions |= ViewStateActions.CLOSE  # Close if file was previously closed
        elif auto_save == 'preserve_opened':
            if is_opened and not is_dirty:
                # Only save if file was already open and didn't have unsaved changes, but never close
                actions |= ViewStateActions.SAVE
        return actions

    async def _set_view_state(self, actions: ViewStateActions, view: sublime.View) -> None:
        should_save = bool(actions & ViewStateActions.SAVE)
        should_close = bool(actions & ViewStateActions.CLOSE)
        if should_save and view.is_dirty():
            # The save operation must be blocking in case the tab should be closed afterwards
            view.run_command('save', {'async': not should_close, 'quiet': True})
            # Allow async thread to process save notifications before closing the file or the method returns.
            await tick()
        if should_close and not view.is_dirty():
            future = asyncio.get_running_loop().create_future()
            view.close(partial(run_on_asyncio_thread, future.set_result))  # type: ignore
            await future

    def _set_selected_sheets(self, sheets: list[sublime.Sheet]) -> None:
        if len(sheets) > 1 and len(self.window.selected_sheets()) != len(sheets):
            self.window.select_sheets(sheets)

    def _set_focused_sheet(self, sheet: sublime.Sheet | None) -> None:
        if sheet and sheet != self.window.active_sheet():
            self.window.focus_sheet(sheet)

    def _notify_after_resource_operations(
        self, created_files: list[FileCreate], renamed_files: list[FileRename], deleted_files: list[FileDelete]
    ) -> None:
        if mgr := self.manager():
            if created_files:
                mgr.notify_did_create_files(created_files)
            if renamed_files:
                mgr.notify_did_rename_files(renamed_files)
            if deleted_files:
                mgr.notify_did_delete_files(deleted_files)

    def decode_semantic_token(
        self,
        types_legend: tuple[str, ...],
        modifiers_legend: tuple[str, ...],
        token_type_encoded: int,
        token_modifiers_encoded: int
    ) -> tuple[str, list[str], str | None]:
        return decode_semantic_token(
            types_legend, modifiers_legend, self._semantic_tokens_map, token_type_encoded, token_modifiers_encoded)

    def session_buffers_by_visibility(
        self
    ) -> tuple[list[tuple[SessionBufferProtocol, SessionViewProtocol]], list[SessionBufferProtocol]]:
        selected_sheets = set(itertools.chain.from_iterable(
            self.window.selected_sheets_in_group(group) for group in range(self.window.num_groups())
        ))
        visible_session_buffers: list[tuple[SessionBufferProtocol, SessionViewProtocol]] = []
        not_visible_session_buffers: list[SessionBufferProtocol] = []
        for session_buffer in self.session_buffers_async():
            for session_view in session_buffer.session_views:
                if (sheet := session_view.view.sheet()) and sheet in selected_sheets:
                    visible_session_buffers.append((session_buffer, session_view))
                    break
            else:
                not_visible_session_buffers.append(session_buffer)
        return visible_session_buffers, not_visible_session_buffers

    def visible_session_views(self) -> set[SessionViewProtocol]:
        return set(sv for sv in self.session_views_async() if (sheet := sv.view.sheet()) and sheet.is_selected())

    # --- Workspace Pull Diagnostics -----------------------------------------------------------------------------------

    def do_workspace_diagnostics_async(self) -> None:
        if not self.get_workspace_folders():
            return
        for identifier in self.diagnostics.workspace_diagnostics_identifiers:
            if self.workspace_diagnostics_pending_responses.get(identifier) is not None:
                # The server is probably leaving the request open intentionally, in order to continuously stream updates
                # via $/progress notifications.
                continue
            self.create_task(self._do_workspace_diagnostics_async(identifier))

    async def _do_workspace_diagnostics_async(self, identifier: DiagnosticsIdentifier) -> None:
        previous_result_ids: list[PreviousResultId] = [
            {'uri': uri, 'value': result_id} for (uri, id_), result_id in self.diagnostics_result_ids.items()
            if id_ == identifier and result_id is not None
        ]
        params: WorkspaceDiagnosticParams = {'previousResultIds': previous_result_ids}
        if identifier is not None:
            params['identifier'] = identifier
        self.workspace_diagnostics_pending_responses[identifier] = req = self.request(
            Request.workspaceDiagnostic(
                params,
                on_partial_result=partial(
                    self._on_workspace_diagnostics_async, identifier, reset_pending_response=False
                ),
            ),
        )
        response = await req
        if isinstance(response, Error):
            if (
                response.code == LSPErrorCodes.ServerCancelled
                and is_diagnostic_server_cancellation_data(response.data)
                and response.data['retriggerRequest']
            ):
                # Retrigger the request after a short delay, but don't reset the pending response variable for this
                # moment, to prevent new requests of this type in the meanwhile. The delay is used in order to prevent
                # infinite cycles of cancel -> retrigger, in case the server is busy.
                await asyncio.sleep(WORKSPACE_DIAGNOSTICS_RETRIGGER_DELAY / 1000.0)
                self.create_task(self._do_workspace_diagnostics_async(identifier))
                return
            self.workspace_diagnostics_pending_responses[identifier] = None
            return
        self._on_workspace_diagnostics_async(identifier, response)

    def _on_workspace_diagnostics_async(
        self,
        identifier: DiagnosticsIdentifier,
        response: WorkspaceDiagnosticReportPartialResult | WorkspaceDiagnosticReport,
        *,
        reset_pending_response: bool = True
    ) -> None:
        if reset_pending_response:
            self.workspace_diagnostics_pending_responses[identifier] = None
        for report in response['items']:
            uri = normalize_uri(report['uri'])
            version = report['version']
            # Skip if outdated
            if isinstance(version, int) and (session_buffer := self.get_session_buffer_for_uri_async(uri)) and \
                    version < session_buffer.last_synced_version:
                continue
            self.diagnostics_result_ids[(uri, identifier)] = report.get('resultId')
            diagnostics = report['items'] if is_workspace_full_document_diagnostic_report(report) else None
            self.handle_diagnostics_async(uri, identifier, version, diagnostics)

    # --- workspace/didChangeConfiguration -----------------------------------------------------------------------------

    def on_server_settings_changed(self, settings: DottedDict) -> None:
        self.config.settings = settings
        # https://github.com/microsoft/language-server-protocol/issues/676#issuecomment-486694408
        params: DidChangeConfigurationParams = {
            'settings': None if self.should_notify_did_change_configuration() else self._get_resolved_settings()
        }
        self.send_notification(Notification('workspace/didChangeConfiguration', params))

    # --- server request handlers --------------------------------------------------------------------------------------

    @request_handler('window/showMessageRequest')
    async def on_window_show_message_request(self, params: ShowMessageRequestParams) -> MessageActionItem | None:
        if mgr := self.manager():
            return await mgr.handle_message_request(self.config.name, params)
        return None

    @notification_handler('window/showMessage')
    def on_window_show_message(self, params: ShowMessageParams) -> None:
        if mgr := self.manager():
            mgr.handle_show_message(self.config.name, params)

    @notification_handler('window/logMessage')
    def on_window_log_message(self, params: LogMessageParams) -> None:
        if mgr := self.manager():
            mgr.handle_log_message(self.config.name, params)

    @request_handler('workspace/workspaceFolders')
    async def on_workspace_workspace_folders(self, _: None) -> list[LspWorkspaceFolder]:
        return [wf.to_lsp() for wf in self._workspace_folders]

    @request_handler('workspace/configuration')
    async def on_workspace_configuration(self, params: ConfigurationParams) -> list[LSPAny]:
        items: list[LSPAny] = []
        requested_items = params.get("items") or []
        for requested_item in requested_items:
            configuration = self.config.settings.copy(requested_item.get('section') or None)
            if isinstance(self._plugin, AbstractPlugin):
                items.append(self._plugin.on_workspace_configuration(requested_item, configuration))
            else:
                items.append(configuration)
        return sublime.expand_variables(items, self._variables)

    @request_handler('workspace/applyEdit')
    async def on_workspace_apply_edit(self, params: ApplyWorkspaceEditParams) -> ApplyWorkspaceEditResult:
        return (
            await self.apply_workspace_edit(
                params['edit'],
                label=params.get('label'),
                is_refactoring=metadata.get('isRefactoring', False) if (metadata := params.get('metadata')) else False,
            )
        )[0]

    @request_handler('workspace/codeLens/refresh')
    async def on_workspace_code_lens_refresh(self, _: None) -> tuple[None, PostResponseCallback]:

        def continue_after_response() -> None:
            visible_session_buffers, not_visible_session_buffers = self.session_buffers_by_visibility()
            for session_buffer, session_view in visible_session_buffers:
                session_buffer.create_task(session_buffer.do_code_lenses(session_view.view))
            for session_buffer in not_visible_session_buffers:
                session_buffer.set_pending_refresh(RequestFlags.CODE_LENS)

        return (None, continue_after_response)

    @request_handler('workspace/semanticTokens/refresh')
    async def on_workspace_semantic_tokens_refresh(self, _: None) -> tuple[None, PostResponseCallback]:

        def continue_after_response() -> None:
            visible_session_buffers, not_visible_session_buffers = self.session_buffers_by_visibility()
            for session_buffer, session_view in visible_session_buffers:
                if session_view.get_request_flags() & RequestFlags.SEMANTIC_TOKENS:
                    session_buffer.create_task(session_buffer.do_semantic_tokens(session_view.view))
                else:
                    session_buffer.set_pending_refresh(RequestFlags.SEMANTIC_TOKENS)
            for session_buffer in not_visible_session_buffers:
                session_buffer.set_pending_refresh(RequestFlags.SEMANTIC_TOKENS)

        return (None, continue_after_response)

    @request_handler('workspace/inlayHint/refresh')
    async def on_workspace_inlay_hint_refresh(self, _: None) -> tuple[None, PostResponseCallback]:

        def continue_after_response() -> None:
            visible_session_buffers, not_visible_session_buffers = self.session_buffers_by_visibility()
            for session_buffer, session_view in visible_session_buffers:
                if session_view.get_request_flags() & RequestFlags.INLAY_HINT:
                    session_buffer.create_task(session_buffer.do_inlay_hints(session_view.view))
                else:
                    session_buffer.set_pending_refresh(RequestFlags.INLAY_HINT)
            for session_buffer in not_visible_session_buffers:
                session_buffer.set_pending_refresh(RequestFlags.INLAY_HINT)

        return (None, continue_after_response)

    @request_handler('workspace/diagnostic/refresh')
    async def on_workspace_diagnostic_refresh(self, _: None) -> tuple[None, PostResponseCallback]:
        return (None, self._refresh_diagnostics)

    def _refresh_diagnostics(self) -> None:
        visible_session_buffers, not_visible_session_buffers = self.session_buffers_by_visibility()
        for session_buffer, session_view in visible_session_buffers:
            view = session_view.view
            session_buffer.create_task(
                session_buffer.do_document_diagnostic(view, view.change_count(), forced_update=True)
            )
        for session_buffer in not_visible_session_buffers:
            session_buffer.set_pending_refresh(RequestFlags.DIAGNOSTIC)

    @request_handler('workspace/textDocumentContent/refresh')
    async def on_workspace_text_document_content_refresh(self, params: TextDocumentContentRefreshParams
    ) -> tuple[None, PostResponseCallback]:

        def continue_after_response(uri: DocumentUri) -> None:
            self.create_task(self._refresh_text_document_content(uri))

        return (None, partial(continue_after_response, params['uri']))

    async def _refresh_text_document_content(self, uri: DocumentUri) -> None:
        for view in self.window.views():
            try:
                candidate_uri = uri_from_view(view)
            except MissingUriError:
                continue
            if candidate_uri != uri:
                continue
            response: TextDocumentContentResult | Error = await self.request(
                Request('workspace/textDocumentContent', {'uri': uri})
            )
            if isinstance(response, Error):
                sublime.status_message(f"Error getting content: {response}")
                break
            new_content = response['text'].replace('\r', '')
            if new_content == entire_content(view):
                break

            def continue_on_main_thread(view: sublime.View, new_content: str) -> None:
                if not view.is_valid():
                    return
                content_region = entire_content_region(view)
                selection_region = first_selection_region(view)
                selection = view.sel()
                selection.add(content_region)
                with mutable(view):
                    view.run_command('insert', {'characters': new_content})
                # Try to restore original selection if possible
                if selection_region is not None and selection_region.begin() < view.size():
                    selection.clear()
                    selection.add(selection_region)

            await run_on_main_thread(partial(continue_on_main_thread, view, new_content))
            break

    @notification_handler('textDocument/publishDiagnostics')
    def on_text_document_publish_diagnostics(self, params: PublishDiagnosticsParams) -> None:
        self.handle_diagnostics_async(params['uri'], None, None, params['diagnostics'])

    def handle_diagnostics_async(
        self,
        uri: DocumentUri,
        identifier: DiagnosticsIdentifier,
        version: int | None,
        diagnostics: list[Diagnostic] | None
    ) -> None:
        mgr = self.manager()
        if not mgr:
            return
        reason = mgr.should_ignore_diagnostics(uri, self.config)
        if isinstance(reason, str):
            debug("ignoring unsuitable diagnostics for", uri, "reason:", reason)
            return
        if diagnostics is not None:
            self.diagnostics.set_diagnostics(uri, identifier, diagnostics)
            mgr.on_diagnostics_updated()
        # Even if we received an UnchangedDocumentDiagnosticReport (represented by the diagnostics argument being None)
        # we still have to redraw the diagnostic regions in the view to ensure they keep their original positions after
        # a buffer change.
        if session_buffer := self.get_session_buffer_for_uri_async(uri):
            self._publish_diagnostics_to_session_buffer_async(
                session_buffer, self.diagnostics.get_diagnostics_for_uri(uri), version)

    def clear_diagnostics_for_uri(self, uri: DocumentUri) -> None:
        self.diagnostics.clear_diagnostics(uri)
        # Forget the result IDs as well, otherwise the server could respond with an unchanged report to the next pull
        # diagnostics request and the diagnostics which were cleared here wouldn't be restored.
        for key in [key for key in self.diagnostics_result_ids if key[0] == uri]:
            del self.diagnostics_result_ids[key]
        if mgr := self.manager():
            mgr.on_diagnostics_updated()

    @request_handler('client/registerCapability')
    async def on_client_register_capability(self, params: RegistrationParams) -> tuple[None, PostResponseCallback]:
        new_diagnostics_provider = False
        new_workspace_diagnostics_provider = False
        for registration in params["registrations"]:
            capability_path, registration_path = method_to_capability(registration["method"])
            if self.config.is_disabled_capability(capability_path):
                continue
            options = registration.get("registerOptions")
            if not isinstance(options, dict):
                options = {}
            options = self.config.filter_out_disabled_capabilities(capability_path, options)
            registration_id = registration["id"]
            if capability_path == 'diagnosticProvider':
                new_diagnostics_provider = True
                options = cast('DiagnosticOptions', options)
                self.diagnostics.register_provider(registration_id, options)
                if options['workspaceDiagnostics']:
                    new_workspace_diagnostics_provider = True
                continue
            debug(f"{self.config.name}: registering capability:", capability_path)
            data = _RegistrationData(registration_id, capability_path, registration_path, options)
            self._registrations[registration_id] = data
            if data.selector:
                # The registration is applicable only to certain buffers, so let's check which buffers apply.
                for sb in self.session_buffers_async():
                    data.check_applicable(sb)
            else:
                # The registration applies globally to all buffers.
                self.capabilities.register(registration_id, capability_path, registration_path, options)
                # We must inform our SessionViews of the new capabilities, in case it's for instance a hoverProvider
                # or a completionProvider for trigger characters.
                for sv in self.session_views_async():
                    inform = partial(sv.on_capability_added_async, registration_id, capability_path, options)
                    # Inform only after the response is sent, otherwise we might start doing requests for capabilities
                    # which are technically not yet done registering.
                    asyncio.get_running_loop().call_soon(inform)
            if capability_path == "didChangeWatchedFilesProvider":
                capability_options = cast('DidChangeWatchedFilesRegistrationOptions', options)
                self.register_file_system_watchers(registration_id, capability_options['watchers'])

        def continue_after_response() -> None:
            if new_diagnostics_provider:
                self._refresh_diagnostics()
            if new_workspace_diagnostics_provider:
                self.do_workspace_diagnostics_async()

        return (None, continue_after_response)

    @request_handler('client/unregisterCapability')
    async def on_client_unregister_capability(self, params: UnregistrationParams) -> None:
        unregistrations = params["unregisterations"]  # typo in the official specification
        for unregistration in unregistrations:
            registration_id = unregistration["id"]
            capability_path, registration_path = method_to_capability(unregistration["method"])
            if capability_path == 'diagnosticProvider':
                if (identifier := self.diagnostics.unregister_provider(registration_id)) is not None:
                    self._on_diagnostic_stream_removed_async(identifier)
                continue
            debug(f"{self.config.name}: unregistering capability:", capability_path)
            data = self._registrations.pop(registration_id, None)
            if capability_path == "didChangeWatchedFilesProvider":
                self.unregister_file_system_watchers(registration_id)
            if data and not data.selector:
                discarded = self.capabilities.unregister(registration_id, capability_path, registration_path)
                # We must inform our SessionViews of the removed capabilities, in case it's for instance a hoverProvider
                # or a completionProvider for trigger characters.
                if isinstance(discarded, dict):
                    for sv in self.session_views_async():
                        sv.on_capability_removed_async(registration_id, capability_path)

    def _on_diagnostic_stream_removed_async(self, identifier: str) -> None:
        # Forget the result IDs of the removed stream, so that the diagnostics are pulled from scratch if a provider
        # with the same identifier gets registered again.
        for key in [key for key in self.diagnostics_result_ids if key[1] == identifier]:
            del self.diagnostics_result_ids[key]
        for sb in self.session_buffers_async():
            if uri := sb.get_uri():
                self._publish_diagnostics_to_session_buffer_async(sb, self.diagnostics.get_diagnostics_for_uri(uri))
        if mgr := self.manager():
            mgr.on_diagnostics_updated()

    def register_file_system_watchers(self, registration_id: str, watchers: list[FileSystemWatcher]) -> None:
        if not self._watcher_impl:
            return
        self.unregister_file_system_watchers(registration_id)
        # List of patterns aggregated by base path and kind.
        aggregated_watchers: dict[tuple[str, WatchKind], list[str]] = {}
        for config in watchers:
            kind = config.get("kind") or DEFAULT_WATCH_KIND
            glob_pattern = config["globPattern"]
            if isinstance(glob_pattern, str):
                for folder in self.get_workspace_folders():
                    aggregated_watchers.setdefault((folder.path, kind), []).append(glob_pattern)
            else:  # RelativePattern
                pattern = glob_pattern["pattern"]
                base = glob_pattern["baseUri"]  # URI or WorkspaceFolder
                _, base_path = parse_uri(base if isinstance(base, str) else base["uri"])
                aggregated_watchers.setdefault((base_path, kind), []).append(pattern)
        file_watchers: list[FileWatcher] = []
        for (base_path, kind), patterns in aggregated_watchers.items():
            ignores = self._get_global_ignore_globs(base_path)
            watcher_kind = lsp_watch_kind_to_file_watcher_event_types(kind)
            file_watchers.append(self._watcher_impl.create(base_path, patterns, watcher_kind, ignores, self))
        self._dynamic_file_watchers[registration_id] = file_watchers

    def unregister_file_system_watchers(self, registration_id: str) -> None:
        if file_watchers := self._dynamic_file_watchers.pop(registration_id, None):
            for file_watcher in file_watchers:
                file_watcher.destroy()

    @request_handler('window/showDocument')
    async def on_window_show_document(self, params: ShowDocumentParams) -> ShowDocumentResult:
        uri = params.get("uri")
        if params.get("external"):
            return {"success": await self.open_externally(uri)}
        # TODO: ST API does not allow us to say "do not focus this new view"
        result = await self.open_uri(uri, params.get("selection"))
        return {"success": bool(result)}

    @request_handler('window/workDoneProgress/create')
    async def on_window_work_done_progress_create(self, params: WorkDoneProgressCreateParams) -> None:
        self._progress[params['token']] = None

    def _invoke_views(self, request: Request[Any, Any], method: str, *args: Any) -> None:
        if request.view:
            if sv := self.session_view_for_view_async(request.view):
                getattr(sv, method)(*args)
        else:
            for sv in self.session_views_async():
                getattr(sv, method)(*args)

    def _create_window_progress_reporter(self, token: ProgressToken, value: WorkDoneProgressBegin) -> None:
        self._progress[token] = WindowProgressReporter(
            window=self.window,
            key=f"lspprogress{self.config.name}{token}",
            title=value["title"],
            message=value.get("message")
        )

    @notification_handler('$/progress')
    def on_progress(self, params: ProgressParams) -> None:
        token = params['token']
        value = params['value']
        # Partial Result Progress
        # https://microsoft.github.io/language-server-protocol/specifications/specification-current/#partialResults
        if isinstance(token, str) and token.startswith(_PARTIAL_RESULT_PROGRESS_PREFIX):
            request_id = int(token[len(_PARTIAL_RESULT_PROGRESS_PREFIX):])
            request = self._pending_requests[request_id].request
            if request.on_partial_result:
                request.on_partial_result(value)
            return
        # Work Done Progress
        # https://microsoft.github.io/language-server-protocol/specifications/specification-current/#workDoneProgress
        if isinstance(value, dict) and 'kind' in value:
            kind = value['kind']
            if token not in self._progress:
                # If the token is not in the _progress map then that could mean two things:
                #
                # 1) The server is reporting on our client-initiated request progress. In that case, the progress token
                #    should be of the form $_WORK_DONE_PROGRESS_PREFIX$RequestId. We try to parse it, and if it
                #    succeeds, we can delegate to the appropriate session view instances.
                #
                # 2) The server is not spec-compliant and reports progress using server-initiated progress but didn't
                #    call window/workDoneProgress/create before hand. In that case, we check the 'kind' field of the
                #    progress data. If the 'kind' field is 'begin', we set up a progress reporter anyway.
                try:
                    token = str(token)
                    request_id = int(token[len(_WORK_DONE_PROGRESS_PREFIX):])
                    request = self._pending_requests[request_id].request
                    self._invoke_views(request, "on_request_progress", request_id, params)
                except (TypeError, IndexError, ValueError, KeyError):
                    # The parse failed so possibility (1) is apparently not applicable. At this point we may still be
                    # dealing with possibility (2).
                    if kind == 'begin':
                        # We are dealing with possibility (2), so create the progress reporter now.
                        value = cast('WorkDoneProgressBegin', value)
                        self._create_window_progress_reporter(token, value)
                    else:
                        debug(f'unknown $/progress token: {token}')
                return
            if kind == 'begin':
                value = cast('WorkDoneProgressBegin', value)
                self._create_window_progress_reporter(token, value)
            elif kind == 'report':
                value = cast('WorkDoneProgressReport', value)
                progress = self._progress[token]
                if progress is None:
                    debug(f'$/progress report without begin for token: {token}')
                    return
                progress(value.get("message"), value.get("percentage"))
            elif kind == 'end':
                value = cast('WorkDoneProgressEnd', value)
                progress = self._progress.pop(token)
                if progress is None:
                    debug(f'$/progress end without begin for token: {token}')
                    return
                title = progress.title
                progress = None
                message = value.get('message')
                if message:
                    self.window.status_message(title + ': ' + message)

    # --- shutdown dance -----------------------------------------------------------------------------------------------

    async def end(self) -> None:
        if self._exiting:
            return
        self._exiting = True
        self._end_requested = True
        if self._plugin:
            self._plugin.on_session_end_async(None, None)
            self._plugin = None
        exceptions = await gather_and_flatten_exceptions(
            *(self.shutdown_session_view(sv) for sv in self.session_views_async())
        )
        self.capabilities.clear()
        self._registrations.clear()
        for watcher in self._static_file_watchers:
            watcher.destroy()
        self._static_file_watchers = []
        for watcher in itertools.chain.from_iterable(self._dynamic_file_watchers.values()):
            watcher.destroy()
        self._dynamic_file_watchers = {}
        exceptions.extend(await self.cancel_all_tasks())
        try:
            result = await self.request(Request.shutdown())
            if isinstance(result, Error):
                exceptions.append(result)
        except Exception as ex:
            exceptions.append(ex)
        finally:
            try:
                await self.exit()
            except Exception as ex:
                exceptions.append(ex)
            exceptions_log(f"Errors occurred during shutdown of {self.config.name}", exceptions)

    async def shutdown_session_view(self, session_view: SessionViewProtocol) -> list[Exception]:
        for status_key in self._status_messages:
            session_view.view.erase_status(status_key)
        return await session_view.shutdown()

    async def on_transport_close(self, exit_code: int, exception: Exception | None) -> None:
        # Can be called twice when initialization fails after the transport has started: once by the teardown of the
        # transport and once by initialize(). Note that `self._transport` can't be used for this check, because exit()
        # clears it before the transport closes.
        if self._transport_closed:
            return
        self._transport_closed = True
        self._exiting = True
        self._transport = None
        pending_requests = list(self._pending_requests.items())
        self._pending_requests.clear()
        for request_id, pending in pending_requests:
            # No reply will ever arrive, so this is the last chance to tell the views that the request has finished.
            self._invoke_views(pending.request, "on_request_finished_async", request_id)
            pending.on_error(Error(ErrorCodes.InternalError, "transport closed").to_lsp())
        if self._plugin:
            if isinstance(self._plugin, LspPlugin):
                self._plugin.on_session_end_async(exit_code, exception)
                await self._plugin.on_session_end(exit_code, exception)
            else:
                self._plugin.on_session_end_async(exit_code, exception)
            self._plugin = None
        if mgr := self.manager():
            await mgr.on_post_exit(self, exit_code, exception)

    # --- RPC message handling ----------------------------------------------------------------------------------------

    def request(self, r: Request[P_contra, R]) -> CancellableRequest[R]:
        """
        Make a request to the language server.

        You must call this method from the asyncio thread.

        ```py
        result = await session.request(Request(...))
        if isinstance(result, Error):
            print(result.code, result.message)
        else:
            print(result)
        ```
        """
        self.request_id += 1
        request_id = self.request_id
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        result = CancellableRequest(future, request_id, self)
        if self._exiting and r.method != "shutdown":
            future.cancel()
            return result
        if r.progress and isinstance(r.params, dict):
            r.params["workDoneToken"] = _WORK_DONE_PROGRESS_PREFIX + str(request_id)
        if r.on_partial_result and isinstance(r.params, dict):
            r.params["partialResultToken"] = _PARTIAL_RESULT_PROGRESS_PREFIX + str(request_id)

        def on_result(result: R) -> None:
            # Future may have been cancelled.
            if not future.done():
                future.set_result(result)

        def on_error(error: ResponseError) -> None:
            # Future may have been cancelled.
            if not future.done():
                future.set_result(Error.from_lsp(error))

        pending = _PendingRequest(r, on_result, on_error)
        self._pending_requests[request_id] = pending
        self._invoke_views(r, "on_request_started_async", result, r)
        if middlewares := self._get_client_request_middlewares(r.method):

            def on_middlewares_done(task: asyncio.Task) -> None:
                # Also when the task was cancelled before it started.
                if task.cancelled():
                    on_error({"code": LSPErrorCodes.RequestCancelled, "message": "Request canceled by client"})

            task = self.create_task(self._send_request_through_middlewares(request_id, pending, middlewares))
            task.add_done_callback(on_middlewares_done)
            pending.middleware_task = task
        else:
            self.create_task(self._send_request_payload(request_id, pending))
        return result

    def _get_client_request_middlewares(self, method: str) -> list[ClientRequestMiddleware]:
        """
        The middlewares that plugins registered for this session and method: those of the plugins of the other sessions
        in this window, in the alphabetical order of their configuration names, and then that of this session's plugin,
        which applies even before the manager has the session.
        """
        middlewares: list[ClientRequestMiddleware] = []
        if manager := self.manager():
            sessions = sorted(manager.get_sessions(), key=lambda session: session.config.name)
            middlewares.extend(
                middleware for session in sessions
                if session is not self and not session.exiting and session.plugin
                and (middleware := session.plugin.get_client_request_middleware(self.config.name, method))
            )
        if self._plugin and (middleware := self._plugin.get_client_request_middleware(None, method)
                             or self._plugin.get_client_request_middleware(self.config.name, method)):
            middlewares.append(middleware)
        return middlewares

    async def _send_request_through_middlewares(
        self, request_id: int, pending: _PendingRequest, middlewares: list[ClientRequestMiddleware]
    ) -> None:
        """
        Run the request through the middlewares and resolve it with their result.

        The `send_request` of the last middleware sends the request with the same request ID, so that progress,
        cancellation and the plugin hooks work as for any other request, but it takes over the callbacks of the pending
        request to pass the response back up the chain.
        """
        r = pending.request
        # The callbacks of the caller.
        on_result = pending.on_result
        on_error = pending.on_error
        forwarded = False

        async def send(params: Any) -> Any:
            nonlocal forwarded
            if forwarded:
                raise RuntimeError(f"send_request() of a middleware for {r.method} may be called at most once")
            forwarded = True
            if self._pending_requests.get(request_id) is not pending:
                return Error(ErrorCodes.InternalError, "transport closed")
            response: asyncio.Future[Any] = asyncio.get_running_loop().create_future()

            def on_response_result(result: Any) -> None:
                if not response.done():
                    response.set_result(result)

            def on_response_error(error: ResponseError) -> None:
                if not response.done():
                    response.set_result(Error.from_lsp(error))

            pending.on_result = on_response_result
            pending.on_error = on_response_error
            r.params = params
            # Sent in a task of its own, like any other request, so that a cancellation doesn't interrupt the write.
            self.create_task(self._send_request_payload(request_id, pending))
            return await response

        def chain(index: int) -> SendRequest:
            if index == len(middlewares):
                return send
            middleware = middlewares[index]
            return lambda params: middleware(params, r.view, chain(index + 1))

        try:
            result = await chain(0)(r.params)
        except Error as error:
            result = error
        except Exception as ex:
            exception_log(f"Error in client request middleware for {r.method}", ex)
            result = Error.from_exception(ex)
        finally:
            pending.middleware_task = None
        if not forwarded and self._pending_requests.get(request_id) is pending:
            # The middlewares answered without sending the request to the server.
            del self._pending_requests[request_id]
            self._invoke_views(r, "on_request_finished_async", request_id)
        if isinstance(result, Error):
            on_error(result.to_lsp())
        else:
            on_result(result)

    async def _send_request_payload(self, request_id: int, pending: _PendingRequest) -> None:

        def is_cancelled() -> bool:
            # A cancelled request (or one whose transport has closed) is no longer pending.
            return self._pending_requests.get(request_id) is not pending

        if is_cancelled():
            return
        r = pending.request
        try:
            if self._plugin and isinstance(self._plugin, AbstractPlugin):
                self._plugin.on_pre_send_request_async(request_id, r)
            elif self._plugin:
                client_request = cast('ClientRequest', cast('object', {'method': r.method, 'params': r.params}))
                self._plugin.on_pre_send_request_async(client_request, r.view)
                r.params = client_request['params']
        except Exception as ex:
            # Don't leave the caller waiting for a response to a request that is never sent.
            exception_log(f"Error in plugin hook before sending request {r.method}", ex)
            if not is_cancelled():
                del self._pending_requests[request_id]
                self._invoke_views(r, "on_request_finished_async", request_id)
                pending.on_error(Error.from_exception(ex).to_lsp())
            return
        if is_cancelled():
            # The plugin hook cancelled the request.
            return
        # Nothing below may suspend before the transport has written the payload: `send_payload` reaches the write
        # without yielding to the event loop. Otherwise, a cancellation in between would send `$/cancelRequest` for a
        # request that hasn't been written yet.
        pending.sent = True
        self._logger.outgoing_request(request_id, r.method, r.params)
        await self.send_payload(r.to_payload(request_id))

    @deprecated("use Session.request instead")
    def send_request_async(
        self,
        request: Request[P_contra, R],
        on_result: Callable[[R], None],
        on_error: Callable[[ResponseError], None] | None = None
    ) -> int:
        """You can call this method from any thread. Callbacks will run in the asyncio thread."""

        def do_request() -> int:
            result = self.request(request)

            def on_done(future: asyncio.Future[R | Error]) -> None:
                if future.cancelled():
                    return
                if ex := future.exception():
                    exception_log(f"Unhandled exception during request {request.method}", ex)
                    return
                result = future.result()
                if isinstance(result, Error):
                    if callable(on_error):
                        on_error(result.to_lsp())
                    else:
                        exception_log("Response error is ignored", result)
                else:
                    on_result(result)

            result._future.add_done_callback(on_done)
            return result.id

        # Quite an involved method body, but it's necessary as this method may be called from sublime's worker thread in
        # some LSP-* packages (and in this package itself are also still call sites, although those call sites guarantee
        # it's invoked from the asyncio thread).
        try:
            # Check if we're already running inside the asyncio thread. If not, this call will throw RuntimeError.
            asyncio.get_running_loop()
            # We're already running inside the asyncio thread, so we can just go ahead and do the request directly.
            return do_request()
        except RuntimeError:
            # We're not running in the asyncio thread, so we have to use a complicated threading condition variable.
            pass
        request_id: int | None = None

        def set_request_id() -> None:
            nonlocal request_id
            with self._threading_condition:
                try:
                    request_id = do_request()
                except:  # ruff: ignore[bare-except]
                    request_id = -1
                finally:
                    self._threading_condition.notify()

        with self._threading_condition:
            run_on_asyncio_thread(set_request_id)
            self._threading_condition.wait_for(lambda: request_id is not None)
        return request_id  # pyright: ignore[reportReturnType]

    @deprecated("use Session.request instead")
    def send_request(
        self,
        request: Request[P_contra, R],
        on_result: Callable[[R], None],
        on_error: Callable[[ResponseError], None] | None = None,
    ) -> None:
        """You can call this method from any thread. Callbacks will run in the asyncio thread."""
        run_on_asyncio_thread(lambda: self.send_request_async(request, on_result, on_error))

    @deprecated("use Session.request instead")
    def send_request_task(self, request: Request[P_contra, R]) -> Promise[R | Error]:

        async def do() -> R | Error:
            return await self.request(request)

        return self.create_task_and_wrap_in_promise(do())

    @deprecated("use Session.request instead")
    def send_request_task_2(self, request: Request[P_contra, R]) -> tuple[Promise[R | Error], int]:
        task: PackagedTask[R | Error] = Promise.packaged_task()
        promise, resolver = task
        request_id = self.send_request_async(request, resolver, lambda x: resolver(Error.from_lsp(x)))
        return (promise, request_id)

    def cancel_request(self, request_id: int) -> None:
        """
        Cancel a pending request.

        The response handlers are disabled and the error handler is invoked synchronously. The `$/cancelRequest`
        notification is sent to the server in a scheduled task. If the request has not been sent to the server yet,
        then it is never sent, and neither is the `$/cancelRequest` notification.
        """
        if pending := self._pending_requests.get(request_id):
            if task := pending.middleware_task:
                # Stop the middlewares and the requests that they await. Once the last middleware has sent the
                # request, `on_error` belongs to it, and the caller gets the error when the task ends.
                pending.middleware_task = None
                task.cancel()
            error_handler = pending.on_error
            if pending.sent:
                # The server may still reply with a regular result, which must not reach the caller anymore.
                pending.on_result = pending.on_error = lambda _: None
            else:
                # The server will never reply to a request that it never received.
                del self._pending_requests[request_id]
            error_handler({"code": LSPErrorCodes.RequestCancelled, "message": "Request canceled by client"})
            self._invoke_views(pending.request, "on_request_canceled_async", request_id)
            if pending.sent:
                self.send_notification_async(Notification("$/cancelRequest", {"id": request_id}))
            else:
                self._invoke_views(pending.request, "on_request_finished_async", request_id)

    async def notify(self, notification: Notification[P_contra]) -> None:
        """Send a notification to the server."""
        if self._plugin and isinstance(self._plugin, AbstractPlugin):
            self._plugin.on_pre_send_notification_async(notification)
        elif self._plugin:
            client_notification = cast('ClientNotification',
                                       cast('object', {'method': notification.method, 'params': notification.params}))
            self._plugin.on_pre_send_notification_async(client_notification)
            await self._plugin.on_pre_send_notification(client_notification)
            notification.params = cast('P_contra', client_notification['params'])
        self._logger.outgoing_notification(notification.method, notification.params)
        await self.send_payload(notification.to_payload())

    def send_notification_async(self, notification: Notification[P_contra]) -> None:
        """Send a notification to the server. Not thread safe. Must be called from the asyncio thread."""
        self.create_task(self.notify(notification))

    def send_notification(self, notification: Notification[P_contra]) -> None:
        """Send a notification to the server. Thread safe. Can be called from any thread."""
        self.create_task_threadsafe(self.notify(notification))

    async def send_response(self, response: Response[R]) -> None:
        self._logger.outgoing_response(response.request_id, response.result)
        await self.send_payload(response.to_payload())
        if response.post_response_callback:
            response.post_response_callback()

    async def send_error_response(self, request_id: int | str, error: Error) -> None:
        self._logger.outgoing_error_response(request_id, error)
        await self.send_payload({'jsonrpc': '2.0', 'id': request_id, 'error': error.to_lsp()})

    async def exit(self) -> None:
        try:
            await self.notify(Notification.exit())
        finally:
            # Close the transport even if sending the notification failed. Otherwise the server process is left running.
            if transport := self._transport:
                self._transport = None
                await transport.close()

    async def send_payload(self, payload: JSONRPCMessage) -> None:
        if self._transport:
            await self._transport.send(payload)

    async def deduce_payload(
        self,
        payload: JSONRPCMessage
    ) -> tuple[Callable | None, Any, str | int | None, str | None, str | None]:
        if "method" in payload:
            method = payload["method"]
            handler = self._get_handler(method)
            result = payload.get("params")
            if "id" in payload:
                req_id = payload["id"]
                self._logger.incoming_request(req_id, method, result)
                if isinstance(self._plugin, LspPlugin):
                    server_request = cast('ServerRequest', cast('object', {'method': method, 'params': result}))
                    self._plugin.on_server_request_async(server_request)
                    await self._plugin.on_server_request(server_request)
                    result = server_request['params']
                if handler is None:
                    await self.send_error_response(req_id, Error(ErrorCodes.MethodNotFound, method))
                else:
                    return (handler, result, req_id, "request", method)
            else:
                res = (handler, result, None, "notification", method)
                self._logger.incoming_notification(method, result, res[0] is None)
                if self._plugin and isinstance(self._plugin, AbstractPlugin):
                    self._plugin.on_server_notification_async(Notification(method, result))
                elif self._plugin:
                    server_notification = cast('ServerNotification',
                                               cast('object', {'method': method, 'params': result}))
                    self._plugin.on_server_notification_async(server_notification)
                    await self._plugin.on_server_notification(server_notification)
                return res
        elif "id" in payload:
            response_id = payload["id"]
            if response_id is None:  # pyright: ignore[reportUnnecessaryComparison]
                self._logger.incoming_response('<missing>', payload.get("error"), True)
                return (None, None, None, None, None)
            handler, method, result, is_error = self.response_handler(response_id, payload)
            self._logger.incoming_response(response_id, result, is_error)
            response = Response(response_id, result)
            if not is_error and self._plugin:
                if isinstance(self._plugin, AbstractPlugin):
                    self._plugin.on_server_response_async(cast('str', method), response)
                else:
                    server_response = cast('ServerResponse',
                                           cast('object', {'method': method, 'result': response.result}))
                    self._plugin.on_server_response_async(server_response)
                    response.result = server_response['result']
            return handler, response.result, None, None, None
        else:
            debug("Unknown payload type: ", payload)  # pyright: ignore[reportUnreachable]
        return (None, None, None, None, None)

    async def on_payload(self, payload: JSONRPCMessage) -> None:
        handler, result, req_id, typestr, method = await self.deduce_payload(payload)
        if handler:
            try:
                if req_id is None:
                    # server notification or (response to) client request
                    handler(result)
                else:
                    # server request
                    try:
                        response = await handler(result, req_id)
                        # A request handler that returns a Promise resolves it with an `Error` when it fails.
                        if isinstance(response.result, Error):
                            raise response.result
                        await self.send_response(
                            await self._handle_plugin_on_pre_send_response_async(method, result, response)
                        )
                    except Error as err:
                        await self.send_error_response(req_id, err)
                    except Exception as ex:
                        await self.send_error_response(req_id, Error.from_exception(ex))
                        raise
            except Exception as err:
                exception_log(f"Error handling {typestr}", err)
        elif not self._exiting:
            debug("no handler found for payload:", payload)

    async def _handle_plugin_on_pre_send_response_async(
        self, method: str | None, params: Any, response: Response[Any]
    ) -> Response[Any]:
        if method and isinstance(self._plugin, LspPlugin):
            obj = cast('ClientResponse', {'method': method, 'params': params, 'result': response.result})
            self._plugin.on_pre_send_response_async(obj)
            await self._plugin.on_pre_send_response(obj)
        return response

    def response_handler(
        self, response_id: str | int, response: JSONRPCMessage
    ) -> tuple[Callable[[ResponseError], None], str | None, Any, bool]:
        pending = self._pending_requests.pop(response_id, None)
        if not pending:
            error = {"code": ErrorCodes.InvalidParams, "message": f"unknown response ID {response_id}"}
            return (print_to_status_bar, None, error, True)
        request = pending.request
        self._invoke_views(request, "on_request_finished_async", response_id)
        if "result" in response and "error" not in response:
            return (pending.on_result, request.method, response["result"], False)
        if "result" not in response and "error" in response:
            error = response["error"]
        else:
            error = {"code": ErrorCodes.InvalidParams, "message": "invalid response payload"}
        return (pending.on_error, request.method, error, True)

    def _get_handler(self, method: str) -> Callable | None:
        """If we don't have a request/notification handler, look up the request/notification handler in the plugin."""
        name = method2attr(method)
        if self._plugin:
            # Handler added through decorator.
            if handler_name := self._plugin.handler_attr_map.get(name):
                return getattr(self._plugin, handler_name)
            # Handler added through 'm_*' method.
            if isinstance(self._plugin, AbstractPlugin) and (plugin_handler := getattr(self._plugin, name, None)):
                return plugin_handler
        if handler_name := self.handler_attr_map.get(name):
            return getattr(self, handler_name)
        return None
