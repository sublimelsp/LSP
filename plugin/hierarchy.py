from __future__ import annotations

from ..protocol import CallHierarchyIncomingCall
from ..protocol import CallHierarchyItem
from ..protocol import CallHierarchyOutgoingCall
from ..protocol import CallHierarchyPrepareParams
from ..protocol import Range
from ..protocol import TextDocumentPositionParams
from ..protocol import TypeHierarchyItem
from ..protocol import TypeHierarchyPrepareParams
from .core.constants import SYMBOL_KINDS
from .core.paths import simple_path
from .core.protocol import Error
from .core.protocol import P_contra
from .core.protocol import R
from .core.protocol import Request
from .core.registry import get_position
from .core.registry import LspTextCommand
from .core.registry import LspWindowCommand
from .core.tree_view import create_tree_view_sheet
from .core.tree_view import TreeDataProvider
from .core.tree_view import TreeItem
from .core.views import make_command_link
from .core.views import text_document_position_params
from abc import ABC
from abc import abstractmethod
from typing import Any
from typing import Callable
from typing import cast
from typing import Generic
from typing import TYPE_CHECKING
from typing import Union
from typing_extensions import override
from typing_extensions import TypedDict
import sublime
import weakref

if TYPE_CHECKING:
    from .core.promise import Promise
    from .core.sessions import Session

HierarchyItem = Union[CallHierarchyItem, TypeHierarchyItem]


class HierarchyItemWrapper(TypedDict, closed=True):
    item: HierarchyItem
    selectionRange: Range


class HierarchyDataProvider(TreeDataProvider, Generic[P_contra, R]):

    def __init__(
        self,
        weaksession: weakref.ref[Session],
        request_creator: Callable[[P_contra], Request[P_contra, R]],
        request_handler: Callable[[R], Any],
        root_elements: list[HierarchyItemWrapper]
    ) -> None:
        self.weaksession = weaksession
        self.create_request = request_creator
        self.request_handler = request_handler
        self.root_elements = root_elements
        session = self.weaksession()
        self.session_name = session.config.name if session else None

    @override
    def get_children(self, element: HierarchyItemWrapper | None) -> Promise[list[HierarchyItemWrapper]]:
        raise NotImplementedError

    @override
    async def roots(self) -> list[HierarchyItemWrapper]:
        return self.root_elements

    @override
    async def children(self, element: HierarchyItemWrapper) -> list[HierarchyItemWrapper]:
        if session := self.weaksession():
            response = await session.request(self.create_request(cast('P_contra', {'item': element['item']})))
            if not isinstance(response, Error):
                return self.request_handler(response)
        return []

    def get_tree_item(self, element: HierarchyItemWrapper) -> TreeItem:
        item = element['item']
        selection_range = element['selectionRange']
        path = simple_path(self.weaksession(), item['uri'])
        return TreeItem(
            item['name'],
            kind=SYMBOL_KINDS.get(item['kind'], sublime.KIND_AMBIGUOUS),
            description=item.get('detail', ''),
            tooltip="{}:{}".format(path, item['selectionRange']['start']['line'] + 1),
            action_command=('lsp_open_location', {
                'location': {
                    'targetUri': item['uri'],
                    'targetRange': item['range'],
                    'targetSelectionRange': selection_range
                },
                'session_name': self.session_name,
                'flags': sublime.NewFileFlags.ADD_TO_SELECTION | sublime.NewFileFlags.SEMI_TRANSIENT | sublime.NewFileFlags.CLEAR_TO_RIGHT  # ruff: ignore[line-too-long]
            })
        )


def make_data_provider(
    weaksession: weakref.ref[Session], sheet_name: str, direction: int, response: list[HierarchyItemWrapper]
) -> HierarchyDataProvider:
    if sheet_name == "Call Hierarchy":
        if direction == 1:
            return HierarchyDataProvider(weaksession, Request.incomingCalls, incoming_calls_handler, response)
        return HierarchyDataProvider(weaksession, Request.outgoingCalls, outgoing_calls_handler, response)
    if sheet_name == "Type Hierarchy":
        return HierarchyDataProvider(
            weaksession, Request.supertypes if direction == 1 else Request.subtypes, type_hierarchy_handler, response
        )
    raise NotImplementedError(f'{sheet_name} not implemented')


def incoming_calls_handler(response: list[CallHierarchyIncomingCall] | Error | None) -> list[HierarchyItemWrapper]:
    return [
        to_hierarchy_data(call['from'], call['fromRanges'][0] if call['fromRanges'] else None) for call in response
    ] if isinstance(response, list) else []


def outgoing_calls_handler(response: list[CallHierarchyOutgoingCall] | Error | None) -> list[HierarchyItemWrapper]:
    return [to_hierarchy_data(call['to']) for call in response] if isinstance(response, list) else []


def type_hierarchy_handler(response: list[TypeHierarchyItem] | Error | None) -> list[HierarchyItemWrapper]:
    return [to_hierarchy_data(item) for item in response] if isinstance(response, list) else []


def to_hierarchy_data(
    item: CallHierarchyItem | TypeHierarchyItem, selection_range: Range | None = None
) -> HierarchyItemWrapper:
    return {
        'item': item,
        'selectionRange': selection_range or item['selectionRange'],
    }


def make_header(session_name: str, sheet_name: str, direction: int, root_elements: list[HierarchyItem]) -> str:
    if sheet_name == "Call Hierarchy":
        label = "Callers of…" if direction == 1 else "Calls from…"
        tooltip = "Show Outgoing Calls" if direction == 1 else "Show Incoming Calls"
    elif sheet_name == "Type Hierarchy":
        label = "Supertypes of…" if direction == 1 else "Subtypes of…"
        tooltip = "Show Subtypes" if direction == 1 else "Show Supertypes"
    else:
        raise NotImplementedError(f'{sheet_name} not implemented')
    new_direction = 2 if direction == 1 else 1
    return '{}: {} {}'.format(sheet_name, label, make_command_link('lsp_hierarchy_toggle', "⇄", {
        'session_name': session_name,
        'sheet_name': sheet_name,
        'direction': new_direction,
        'root_elements': root_elements
    }, tooltip=tooltip))


class LspHierarchyCommand(LspTextCommand, ABC):

    @classmethod
    @abstractmethod
    def request(
        cls, params: TextDocumentPositionParams, view: sublime.View
    ) -> Request[Any, list[HierarchyItem] | None]:
        """A function that generates the initial request when this command is invoked."""
        raise NotImplementedError

    def is_visible(self, event: dict | None = None, point: int | None = None) -> bool:
        if self.applies_to_context_menu(event):
            return self.is_enabled(event, point)
        return True

    async def run(self, event: dict | None = None, point: int | None = None) -> None:
        window = self.view.window()
        session = self.best_session(self.capability)
        if not window or not session:
            return
        position = get_position(self.view, event, point)
        if position is None:
            return
        if self.capability == 'callHierarchyProvider':
            sheet_name = "Call Hierarchy"
        elif self.capability == 'typeHierarchyProvider':
            sheet_name = "Type Hierarchy"
        else:
            raise NotImplementedError(f'{self.capability} not implemented')
        params = text_document_position_params(self.view, position)
        response = await session.request(self.request(params, self.view))
        if not window.is_valid():
            return
        if not response or isinstance(response, Error):
            window.status_message(f"{sheet_name} not available")
            return
        elements = [to_hierarchy_data(item) for item in response]
        header = make_header(session.config.name, sheet_name, 1, elements)
        data_provider = make_data_provider(weakref.ref(session), sheet_name, 1, elements)
        await create_tree_view_sheet(window, sheet_name, data_provider, header)
        open_first(window, session.config.name, elements)


class LspHierarchyToggleCommand(LspWindowCommand):

    async def run(
        self, session_name: str, sheet_name: str, direction: int, root_elements: list[HierarchyItemWrapper]
    ) -> None:
        session = self.session_by_name(session_name)
        if not session:
            return
        header = make_header(session_name, sheet_name, direction, root_elements)
        data_provider = make_data_provider(weakref.ref(session), sheet_name, direction, root_elements)
        await create_tree_view_sheet(self.window, sheet_name, data_provider, header)
        open_first(self.window, session.config.name, root_elements)


def open_first(window: sublime.Window, session_name: str, items: list[HierarchyItemWrapper]) -> None:
    if items and window.is_valid():
        item = items[0]['item']
        window.run_command('lsp_open_location', {
            'location': {
                'targetUri': item['uri'],
                'targetRange': item['range'],
                'targetSelectionRange': item['selectionRange']
            },
            'session_name': session_name,
            'flags': sublime.NewFileFlags.ADD_TO_SELECTION | sublime.NewFileFlags.SEMI_TRANSIENT | sublime.NewFileFlags.CLEAR_TO_RIGHT  # ruff: ignore[line-too-long]
        })


class LspCallHierarchyCommand(LspHierarchyCommand):

    capability = 'callHierarchyProvider'

    @classmethod
    def request(
        cls, params: CallHierarchyPrepareParams, view: sublime.View
    ) -> Request[CallHierarchyPrepareParams, list[CallHierarchyItem] | None]:
        return Request.prepareCallHierarchy(params, view)


class LspTypeHierarchyCommand(LspHierarchyCommand):

    capability = 'typeHierarchyProvider'

    @classmethod
    def request(
        cls, params: TypeHierarchyPrepareParams, view: sublime.View
    ) -> Request[TypeHierarchyPrepareParams, list[TypeHierarchyItem] | None]:
        return Request.prepareTypeHierarchy(params, view)
