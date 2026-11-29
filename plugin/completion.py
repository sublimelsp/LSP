from __future__ import annotations

from ..protocol import Command
from ..protocol import CompletionItem
from ..protocol import CompletionItemDefaults
from ..protocol import CompletionItemKind
from ..protocol import CompletionItemTag
from ..protocol import CompletionList
from ..protocol import EditRangeWithInsertReplace
from ..protocol import InsertReplaceEdit
from ..protocol import InsertTextFormat
from ..protocol import MarkedString
from ..protocol import MarkupContent
from ..protocol import MarkupKind
from ..protocol import Range
from ..protocol import TextEdit
from .core.aio import run_on_asyncio_thread
from .core.constants import COMPLETION_KINDS
from .core.constants import MarkdownLangMap
from .core.edit import apply_text_edits
from .core.logging import debug
from .core.protocol import Error
from .core.protocol import Request
from .core.registry import LspTextCommand
from .core.sessions import Session
from .core.settings import userprefs
from .core.type_converters import range_to_region
from .core.views import FORMAT_MARKUP_CONTENT
from .core.views import FORMAT_STRING
from .core.views import html_wrapper
from .core.views import minihtml
from .core.views import show_lsp_popup
from .core.views import text_document_position_params
from typing import Any
from typing import cast
from typing import ClassVar
from typing import Generator
from typing import List
from typing import NamedTuple
from typing import Tuple
from typing import TYPE_CHECKING
from typing import Union
from typing_extensions import TypeAlias
from typing_extensions import TypeGuard
import asyncio
import html
import sublime
import webbrowser

if TYPE_CHECKING:
    from .core.sessions import CancellableRequest
    from collections.abc import Iterator

SessionName: TypeAlias = str
CompletionResponse: TypeAlias = Union[List[CompletionItem], CompletionList, None]
ResolvedCompletions: TypeAlias = Tuple[Union[CompletionResponse, BaseException], Session]
CompletionsStore: TypeAlias = Tuple[List[CompletionItem], CompletionItemDefaults]


def format_details(detail: str, cutoff_length: int = 80) -> str:
    return html.escape(detail if len(detail) <= cutoff_length else detail[:cutoff_length] + '…')


class CompletionTriggerInfo(NamedTuple):
    trigger: str
    """The text that ST matches the user's input against. For items without a text edit, it also decides the prefix
    that gets replaced."""
    details_label: str
    """The part of the label and `labelDetails.detail` that didn't make it into the trigger and is shown in the details
    instead, or an empty string."""
    label_detail_matched: bool
    """Whether the trigger was chosen because the label combined with `labelDetails.detail` matches `filterText`."""


def completion_trigger_info(label: str, label_detail: str, filter_text: str) -> CompletionTriggerInfo:
    """
    Decide how the `label`, `labelDetails.detail` and `filterText` of an LSP completion item are presented in ST.

    Missing values should be passed as empty strings.
    """
    if label_detail and (label + label_detail).startswith(filter_text):
        if label_detail[0].isalnum() and label.startswith(filter_text):
            # labelDetails.detail is likely a type annotation
            # Don't append it to the trigger: https://github.com/sublimelsp/LSP/issues/2169
            return CompletionTriggerInfo(label, label_detail, True)
        # labelDetails.detail is likely a function signature
        return CompletionTriggerInfo(label + label_detail, '', True)
    if label.startswith(filter_text):
        return CompletionTriggerInfo(label, label + label_detail if label_detail else '', False)
    return CompletionTriggerInfo(filter_text, label + label_detail, False)


def completion_item_trigger(item: CompletionItem) -> str:
    """Return the trigger that `format_completion` creates the ST completion item with."""
    label_details = item.get('labelDetails') or {}
    label_detail = label_details.get('detail') or ""
    return completion_trigger_info(item['label'], label_detail, item.get('filterText') or "").trigger


def format_completion(
    item: CompletionItem,
    index: int,
    can_resolve_completion_items: bool,
    session_name: str,
    item_defaults: CompletionItemDefaults,
    view_id: int
) -> sublime.CompletionItem:
    # This is a hot function. Don't do heavy computations or IO in this function.
    lsp_label_details = item.get('labelDetails') or {}
    lsp_label_description = lsp_label_details.get('description') or ""
    lsp_detail = (item.get('detail') or "").replace("\n", " ")
    completion_kind = item.get('kind')
    kind = COMPLETION_KINDS.get(completion_kind, sublime.KIND_AMBIGUOUS) if completion_kind else sublime.KIND_AMBIGUOUS
    details: list[str] = []
    if can_resolve_completion_items or item.get('documentation'):
        # Not using "make_command_link" in a hot path to avoid slow json.dumps.
        args = f'{{"view_id":{view_id},"command":"lsp_resolve_docs","args":{{"index":{index},"session_name":"{session_name}"}}}}'  # ruff: ignore[line-too-long]
        href = f'subl:lsp_run_text_command_helper {args}'
        details.append(f"<a href='{href}'>More</a>")
    trigger, details_label, label_detail_matched = completion_trigger_info(
        item['label'], lsp_label_details.get('detail') or "", item.get('filterText') or "")
    if details_label:
        details.append(format_details(details_label))
    # When labelDetails.detail is shown next to the label (in the trigger or in the details), the item's detail is
    # likely redundant, so it's only used as a fallback annotation and isn't added to the details.
    if label_detail_matched or not lsp_label_description:
        annotation = lsp_label_description or lsp_detail
    else:
        annotation = lsp_label_description
        if lsp_detail:
            details.append(format_details(lsp_detail))
    if item.get('deprecated') or CompletionItemTag.Deprecated in item.get('tags', []):
        annotation = "DEPRECATED - " + annotation if annotation else "DEPRECATED"
    text_edit = item.get('textEdit', item_defaults.get('editRange'))
    if text_edit and 'insert' in text_edit and 'replace' in text_edit:
        insert_mode = userprefs().completion_insert_mode
        oposite_insert_mode = 'Replace' if insert_mode == 'insert' else 'Insert'
        command_url = "subl:lsp_commit_completion_with_opposite_insert_mode"
        details.append(f"<a href='{command_url}'>{oposite_insert_mode}</a>")
    return sublime.CompletionItem(
        trigger,
        annotation,
        # Not using "sublime.format_command" in a hot path to avoid slow json.dumps.
        f'lsp_select_completion {{"index":{index},"session_name":"{session_name}"}}',
        sublime.CompletionFormat.COMMAND,
        kind,
        flags=sublime.CompletionItemFlags.KEEP_PREFIX,
        details=" | ".join(details)
    )


def get_text_edit_range(text_edit: TextEdit | InsertReplaceEdit, *, reverse_insert_mode: bool) -> Range:
    if 'insert' in text_edit and 'replace' in text_edit:
        text_edit = cast('InsertReplaceEdit', text_edit)
        insert_mode = userprefs().completion_insert_mode
        if reverse_insert_mode:
            insert_mode = 'replace' if insert_mode == 'insert' else 'insert'
        return text_edit.get(insert_mode)  # type: ignore
    text_edit = cast('TextEdit', text_edit)
    return text_edit['range']


def is_range(val: Any) -> TypeGuard[Range]:
    return isinstance(val, dict) and 'start' in val and 'end' in val


def is_edit_range(val: Any) -> TypeGuard[EditRangeWithInsertReplace]:
    return isinstance(val, dict) and 'insert' in val and 'replace' in val


def completion_with_defaults(item: CompletionItem, item_defaults: CompletionItemDefaults) -> CompletionItem:
    """Currently supports defaults for: ["editRange", "insertTextFormat", "data"]."""
    if not item_defaults:
        return item
    default_text_edit: TextEdit | InsertReplaceEdit | None = None
    edit_range = item_defaults.get('editRange')
    if edit_range:
        #  If textEditText is not provided and a list's default range is provided
        # the label property is used as a text.
        new_text = item.get('textEditText') or item['label']
        if is_edit_range(edit_range):
            default_text_edit = {
                'newText': new_text,
                'insert': edit_range.get('insert'),
                'replace': edit_range.get('replace'),
            }
        elif is_range(edit_range):
            default_text_edit = {
                'newText': new_text,
                'range': edit_range
            }
    if default_text_edit and 'textEdit' not in item:
        item['textEdit'] = default_text_edit
    default_insert_text_format = item_defaults.get('insertTextFormat')
    if default_insert_text_format and 'insertTextFormat' not in item:
        item['insertTextFormat'] = default_insert_text_format
    default_data = item_defaults.get('data')
    if default_data and 'data' not in item:
        item['data'] = default_data
    return item


async def query_completions(
    view: sublime.View, location: int, triggered_manually: bool, sessions: list[Session]
) -> tuple[list[sublime.CompletionItem], sublime.AutoCompleteFlags]:
    return _resolve_completions(
        view,
        triggered_manually,
        zip(
            await asyncio.gather(
                *(
                    session.request(Request.complete({**text_document_position_params(view, location)}, view))
                    for session in sessions
                ),
                return_exceptions=True,
            ),
            sessions,
        ),
    )


def _resolve_completions(
    view: sublime.View, triggered_manually: bool, responses: Iterator[ResolvedCompletions]
) -> tuple[list[sublime.CompletionItem], sublime.AutoCompleteFlags]:
    LspSelectCompletionCommand.completions = {}
    items: list[sublime.CompletionItem] = []
    errors: list[BaseException] = []
    flags = _get_userpref_flags()
    view_settings = view.settings()
    include_snippets = view_settings.get("auto_complete_include_snippets") and \
        (triggered_manually or view_settings.get("auto_complete_include_snippets_when_typing"))
    for response, session in responses:
        item_defaults: CompletionItemDefaults = {}
        response_items: list[CompletionItem] = []
        if isinstance(response, BaseException):
            if not isinstance(response, asyncio.CancelledError):
                errors.append(response)
            continue
        if isinstance(response, dict):
            response_items = response["items"] or []
            item_defaults = response.get('itemDefaults') or {}
            if response.get("isIncomplete", False):
                flags |= sublime.AutoCompleteFlags.DYNAMIC_COMPLETIONS
        elif isinstance(response, list):
            response_items = response
        response_items = sorted(response_items, key=lambda item: item.get("sortText") or item["label"])
        LspSelectCompletionCommand.completions[session.config.name] = response_items, item_defaults
        can_resolve_completion_items = session.has_capability('completionProvider.resolveProvider')
        config_name = session.config.name
        items.extend(
            format_completion(
                response_item, index, can_resolve_completion_items, config_name, item_defaults, view.id())
            for index, response_item in enumerate(response_items)
            if include_snippets or response_item.get("kind") != CompletionItemKind.Snippet)
    if items:
        flags |= sublime.AutoCompleteFlags.INHIBIT_REORDER
    if errors:
        error_messages = ", ".join(str(error) for error in errors)
        sublime.status_message(f'Completion error: {error_messages}')
    return items, flags


def _get_userpref_flags() -> sublime.AutoCompleteFlags:
    prefs = userprefs()
    flags = sublime.AutoCompleteFlags.NONE
    if prefs.inhibit_snippet_completions:
        flags |= sublime.AutoCompleteFlags.INHIBIT_EXPLICIT_COMPLETIONS
    if prefs.inhibit_word_completions:
        flags |= sublime.AutoCompleteFlags.INHIBIT_WORD_COMPLETIONS
    return flags


class LspResolveDocsCommand(LspTextCommand):

    async def run(self, index: int, session_name: str, event: dict | None = None) -> None:
        items, item_defaults = LspSelectCompletionCommand.completions[session_name]
        item = completion_with_defaults(items[index], item_defaults)
        language_map: MarkdownLangMap | None = None
        if session := self.session_by_name(session_name):
            language_map = session.markdown_language_id_to_st_syntax_map()
            if session.has_capability('completionProvider.resolveProvider', check_views=True):
                resolved_item = await session.request(Request.resolveCompletionItem(item, self.view))
                item = resolved_item if not isinstance(resolved_item, Error) else item
        detail = ""
        documentation = ""
        if item:
            detail = self._format_documentation(item.get('detail') or "", language_map)
            documentation = self._format_documentation(item.get("documentation") or "", language_map)
        if not documentation:
            markdown: MarkupContent = {"kind": MarkupKind.Markdown, "value": "*No documentation available.*"}
            # No need for a language map here
            documentation = self._format_documentation(markdown, None)
        minihtml_content = ""
        if detail:
            minihtml_content += html_wrapper(detail)
        if documentation:
            if detail:
                minihtml_content += '<hr class="m-0">'
            minihtml_content += html_wrapper(documentation)

        def run_on_main_thread() -> None:
            if not self.view.is_valid():
                return
            show_lsp_popup(
                self.view,
                minihtml_content,
                flags=sublime.PopupFlags.COOPERATE_WITH_AUTO_COMPLETE,
                md=False,
                on_hide=self._on_documentation_close,
                on_navigate=self._on_navigate)
            if listener := self.get_listener():
                listener.on_documentation_popup_toggle(opened=True)

        sublime.set_timeout(run_on_main_thread)

    def _format_documentation(
        self,
        content: MarkedString | MarkupContent,
        language_map: MarkdownLangMap | None
    ) -> str:
        return minihtml(self.view, content, FORMAT_STRING | FORMAT_MARKUP_CONTENT, language_map)

    def _on_documentation_close(self) -> None:
        if listener := self.get_listener():
            listener.on_documentation_popup_toggle(opened=False)

    def _on_navigate(self, href: str) -> None:
        if href.startswith("http"):
            webbrowser.open(href)
            return
        debug('on_navigate unhandled href:', href)


class LspCommitCompletionWithOppositeInsertMode(LspTextCommand):
    active = False

    def run(self, edit: sublime.Edit, event: dict | None = None) -> None:
        LspCommitCompletionWithOppositeInsertMode.active = True
        self.view.run_command("commit_completion")
        LspCommitCompletionWithOppositeInsertMode.active = False


class LspSelectCompletionCommand(LspTextCommand):

    completions: ClassVar[dict[SessionName, CompletionsStore]] = {}

    def want_event(self) -> bool:
        return False

    def run(self, edit: sublime.Edit, index: int, session_name: str) -> None:
        # This command runs synchronously from within "commit_completion", so this is where the flag can be read
        # reliably. Pass it on explicitly rather than reading it later.
        reverse_insert_mode = LspCommitCompletionWithOppositeInsertMode.active
        items, item_defaults = LspSelectCompletionCommand.completions[session_name]
        item = completion_with_defaults(items[index], item_defaults)
        # The same trigger that the committed ST completion item was created with.
        trigger = completion_item_trigger(item)
        # The completion items are committed with the KEEP_PREFIX flag, so before running this command ST rolls the
        # buffer back to its state at the time completions were queried (dropping characters typed while the popup was
        # open). Resolve the text edit range now, while the buffer matches the document the server computed the
        # completions for.
        edit_region: list[int] | None = None
        if text_edit := item.get('textEdit'):
            region = range_to_region(self.view, get_text_edit_range(text_edit, reverse_insert_mode=reverse_insert_mode))
            edit_region = [region.a, region.b]
        args: dict[str, Any] = {
            'session_name': session_name,
            'trigger': trigger,
            'reverse_insert_mode': reverse_insert_mode,
            'edit_region': edit_region,
        }
        session = self.session_by_name(session_name, 'completionProvider.resolveProvider')
        if session and not item.get('additionalTextEdits'):
            # Send the "completionItem/resolve" request before applying the completion, so that the server receives it
            # before the "textDocument/didChange" notification for the completion, and resolves the item against the
            # document that it computed the completions for. The completion is applied right away, without waiting for
            # the response. The additional text edits and the command are applied when the response arrives. The
            # additional text edits are assumed to be before the cursor, like an import, so the completion doesn't move
            # them. This is not guaranteed and is a limitation in current implementation.
            self._resolve_later(session, item)
            item = cast('CompletionItem', {key: value for key, value in item.items() if key != 'command'})
        self.view.run_command('lsp_apply_completion', {**args, 'item': item})

    def _resolve_later(self, session: Session, item: CompletionItem) -> None:
        run_on_asyncio_thread(self._start_resolve, session, item)

    def _start_resolve(self, session: Session, item: CompletionItem) -> None:
        # This runs on the asyncio thread before the change made by the completion is reported to it, so the request is
        # sent before the change.
        request = session.request(Request.resolveCompletionItem(item, self.view))
        session.create_task(self._apply_resolved(session, request, item))

    async def _apply_resolved(
        self, session: Session, request: CancellableRequest[CompletionItem], item: CompletionItem
    ) -> None:
        resolved_item = await request
        if isinstance(resolved_item, Error):
            debug("Error resolving completion item:", resolved_item)
            resolved_item = item
        self.view.run_command('lsp_apply_resolved_completion', {
            'session_name': session.config.name,
            'additional_edits': resolved_item.get('additionalTextEdits') or [],
            'command': resolved_item.get('command') or item.get('command'),
        })


class LspApplyCompletionCommand(LspTextCommand):

    def run(
        self,
        edit: sublime.Edit,
        session_name: str,
        item: CompletionItem,
        trigger: str,
        reverse_insert_mode: bool,
        edit_region: list[int] | None = None
    ) -> None:
        is_snippet = item.get("insertTextFormat", InsertTextFormat.PlainText) == InsertTextFormat.Snippet
        if text_edit := item.get("textEdit"):
            new_text = text_edit["newText"].replace("\r", "")
            if edit_region is None:
                text_edit_region = range_to_region(
                    self.view, get_text_edit_range(text_edit, reverse_insert_mode=reverse_insert_mode))
            else:
                # The region was computed when the completion was selected.
                text_edit_region = sublime.Region(*edit_region)
            for region in self._translated_regions(text_edit_region):
                self.view.erase(edit, region)
            # The text edit range defines what to replace, so the text is inserted without any prefix removal.
            if is_snippet:
                self.view.run_command("insert_snippet", {"contents": new_text})
            else:
                self.view.run_command("insert", {"characters": new_text})
        else:
            new_text = (item.get("insertText") or item["label"]).replace("\r", "")
            # Without a text edit, let ST remove the prefix the same way it does for a non-KEEP_PREFIX completion item.
            self.view.run_command('insert_completion', {
                'trigger': trigger,
                'completion': new_text,
                'format': 'snippet' if is_snippet else 'text',
                'keep_prefix': False,
            })
        if additional_edits := item.get('additionalTextEdits'):
            apply_text_edits(self.view, additional_edits)
        if command := item.get("command"):
            _execute_command(self.view, session_name, command)

    def _translated_regions(self, edit_region: sublime.Region) -> Generator[sublime.Region, None, None]:
        selection = self.view.sel()
        primary_cursor_position = selection[0].b
        for region in reversed(selection):
            # For each selection region, apply the same removal as for the "primary" region.
            # To do that, translate, or offset, the LSP edit region into the non-"primary" regions.
            # The concept of "primary" is our own, and there is no mention of it in the LSP spec.
            translation = region.b - primary_cursor_position
            yield sublime.Region(edit_region.a + translation, edit_region.b + translation)


class LspApplyResolvedCompletionCommand(LspTextCommand):
    """
    Apply the additional text edits and the command of a resolved completion item, after the completion itself was
    applied by `LspApplyCompletionCommand`.
    """

    def run(
        self, edit: sublime.Edit, session_name: str, additional_edits: list[TextEdit], command: Command | None
    ) -> None:
        if additional_edits:
            apply_text_edits(self.view, additional_edits)
        if command:
            _execute_command(self.view, session_name, command)


def _execute_command(view: sublime.View, session_name: str, command: Command) -> None:
    debug(f'Running server command "{command}" for view {view.id()}')
    view.run_command("lsp_execute", {
        "command_name": command["command"],
        "command_args": command.get("arguments"),
        "session_name": session_name
    })
