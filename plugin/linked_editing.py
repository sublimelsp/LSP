from __future__ import annotations

from .core.aio import run_on_main_thread
from .core.constants import ChangeEventAction
from .core.constants import LINKED_EDITING_SCOPE
from .core.constants import RegionKey
from .core.logging import debug
from .core.protocol import Error
from .core.protocol import Request
from .core.settings import userprefs
from .core.views import text_document_position_params
from typing import Callable
from typing import TYPE_CHECKING
from typing import TypeVar
import itertools
import re
import sublime
import sublime_plugin

if TYPE_CHECKING:
    from ..protocol import LinkedEditingRangeParams
    from ..protocol import LinkedEditingRanges
    from .core.sessions import Session


# Used when the language server doesn't provide a word pattern. It rejects whitespace and common delimiters, so that
# for example typing a space after an HTML tag name ends linked editing instead of mirroring the space.
DEFAULT_WORD_PATTERN = re.compile(r"[^\s<>/\\'\"`=(){}\[\],;]*")

# The maximum number of recorded text changes, which are replayed when a response arrives after the view changed.
MAX_RECORDED_CHANGES = 100

# A position in the view. `track_change` works with two kinds of positions:
#
# - An offset into the view, which is what `on_text_changed` uses to update the active ranges.
# - A row and a UTF-16 column, which is what a late response uses. Its ranges are in LSP coordinates and refer to an
#   older version of the view, so they can't be converted to offsets until the changes made since then are replayed.
#
# Both kinds compare correctly with `<` and `==`, which is all that `track_change` needs.
EditPosition = TypeVar('EditPosition', int, 'tuple[int, int]')


def track_change(
    ranges: list[tuple[EditPosition, EditPosition]],
    start: EditPosition,
    end: EditPosition,
    shift: Callable[[EditPosition], EditPosition],
    touched: set[int],
) -> bool:
    """
    Update the ranges in place for a change that replaces the text from `start` to `end`.

    Each range is classified by where the change is relative to it. With the range `<div>` from 1 to 4:

    - Before: the change ends before the range starts, so the whole range moves. A deletion or replacement that ends
      exactly at the start of the range is also before it, for example deleting `<` from 0 to 1.
    - After: the change starts after the range ends, so the range doesn't move. A deletion or replacement that starts
      exactly at the end of the range is also after it, for example deleting `>` from 4 to 5.
    - Inside: the change is within the range, so the end of the range moves and the range is marked as touched. An
      insertion exactly at the start or end of the range is inside of it, so that typing at either end of a tag name
      grows the range. This is the reason why the ranges are not tracked with `View.add_regions`.
    - Anything else partially overlaps the range, for example selecting `<di` and typing over it. Linked editing can't
      continue then, because it's unclear what the new range should be.

    :param      shift:    Maps a position at or after `end` to its position after the change.
    :param      touched:  The indices of the ranges that the change is inside of are added to this set.

    :returns:   `False` if the change partially overlaps a range, in which case the ranges are only partially updated
                and must not be used anymore.
    """
    for i, (a, b) in enumerate(ranges):
        if end < a or (end == a and start < end):
            # The change is before this range.
            ranges[i] = (shift(a), shift(b))
        elif start > b or (start == b and start < end):
            # The change is after this range.
            continue
        elif a <= start and end <= b:
            # The change is inside of this range. An insertion at a boundary of the range is considered to be inside,
            # so that the range grows.
            ranges[i] = (a, shift(b))
            touched.add(i)
        else:
            return False
    return True


def rowcol_shift(change: sublime.TextChange) -> Callable[[tuple[int, int]], tuple[int, int]]:
    r"""
    Return a function that maps a row and UTF-16 column at or after the end of the change to after the change.

    This is the row and column counterpart of adding the length difference of the change to an offset. A position on
    the last row of the change keeps its distance to the end of the change, and lands on the last row of the inserted
    text. A position on a later row only moves by the number of rows that the change added or removed.

    For example, if the change replaces the text from (2, 3) to (2, 5) with `"ab\ncd"`, the inserted text ends at
    (3, 2). Then (2, 7), which is 2 columns after the end of the change, maps to (3, 4), and (4, 1) maps to (5, 1).
    """
    lines = change.str.split('\n')
    # The position where the inserted text ends. Columns are counted in UTF-16 code units, like in LSP.
    end_row = change.a.row + len(lines) - 1
    end_col = (change.a.col_utf16 if len(lines) == 1 else 0) + len(lines[-1].encode('utf-16-le')) // 2

    def shift(position: tuple[int, int]) -> tuple[int, int]:
        row, col = position
        if row == change.b.row:
            return (end_row, end_col + col - change.b.col_utf16)
        return (row + end_row - change.b.row, col)

    return shift


class LinkedEditing:
    """
    Tracks the linked editing ranges of a view and mirrors edits made in one of the ranges into the other ranges.

    The ranges are tracked manually from the text changes instead of with `View.add_regions`, because regions added
    that way don't grow when text is inserted at their boundaries.

    All edits made while linked editing is active, including the mirrored edits, are glued into a single undo group,
    so that undo restores all ranges at once, and typing a word is undone in one step like in regular typing. The undo
    groups are marked when linked editing starts, and glued when it stops, before an undo or redo, and before saving.
    This uses the undocumented built-in commands `mark_undo_groups_for_gluing`, `glue_marked_undo_groups` and
    `unmark_undo_groups_for_gluing`, which are also used by the Vintage package that ships with Sublime Text.

    The text changes are recorded, so that a response that arrives after the user started typing can still be used.
    The ranges of such a response are for the view before those changes, so the changes are replayed to find the
    current ranges and the range that was edited, whose content is then mirrored into the other ranges. The edits made
    before the response arrived are not glued into the undo group.

    For example, with `<div></div>` and the caret after `<div`, the request is sent and the user types `x` before the
    response arrives. The response has the ranges (0, 1)-(0, 4) and (0, 7)-(0, 10) for the text without `x`. Replaying
    the insertion of `x` at (0, 4) grows the first range to (0, 1)-(0, 5) and moves the second range to (0, 8)-(0, 11).
    The first range is marked as touched, so its content `divx` is mirrored into the second range, and the result is
    `<divx></divx>`, just like when the response arrived before the user typed.

    Unless noted otherwise, the methods of this class must be called on the main thread.
    """

    def __init__(self, view: sublime.View) -> None:
        self._view = view
        self._ranges: tuple[sublime.Region, ...] = ()
        self._word_pattern: re.Pattern[str] = DEFAULT_WORD_PATTERN
        # Indices into `_ranges` of the ranges that were edited since the last sync. The edited range is the one whose
        # content gets mirrored into the other ranges, so mirroring is only done if exactly one range was edited.
        self._touched: set[int] = set()
        self._sync_pending = False
        # The selection after the last edit, or when the undo groups were last marked. A different selection means that
        # the caret was moved without an edit.
        self._selection: list[sublime.Region] = []
        # The recent text changes, which are replayed for a late response. Each entry is the change count of the view
        # after a batch of changes, the batch itself, and the action that caused it. `_recorded_since` is the change
        # count of the view before the oldest recorded batch, so the changes since any change count from
        # `_recorded_since` onwards are known.
        self._recorded_changes: list[tuple[int, list[sublime.TextChange], ChangeEventAction]] = []
        self._recorded_since = view.change_count()

    def is_active(self) -> bool:
        """Whether there are linked editing ranges. Safe to call from any thread."""
        return bool(self._ranges)

    def contains(self, point: int) -> bool:
        """Whether the point is inside of or at the boundary of a linked editing range. Safe to call from any thread."""
        return any(r.contains(point) for r in self._ranges)

    def contains_selection(self) -> bool:
        """Whether all selections of the view are inside of the linked editing ranges. Safe to call from any thread."""
        return all(any(r.contains(s) for r in self._ranges) for s in self._view.sel())

    @property
    def ranges(self) -> tuple[sublime.Region, ...]:
        return self._ranges

    def clear(self, *, glue: bool = True) -> None:
        """
        Stop linked editing.

        :param      glue:  Whether to glue the undo groups of the edits made while linked editing was active. Must be
                           `False` after an undo or redo, because the marked undo groups were undone.
        """
        if not self._ranges:
            return
        self._ranges = ()
        self._touched.clear()
        if self._view.is_valid():
            self._view.erase_regions(RegionKey.LINKED_EDITING)
            if glue:
                self._view.run_command("glue_marked_undo_groups")
            self._view.run_command("unmark_undo_groups_for_gluing")

    def glue(self) -> None:
        """Glue the undo groups of the edits made so far, and keep gluing later edits into a new undo group."""
        if self._ranges and self._view.is_valid():
            self._view.run_command("glue_marked_undo_groups")
            self._view.run_command("mark_undo_groups_for_gluing")
            self._selection = list(self._view.sel())

    def on_selection_modified(self) -> None:
        """Stop linked editing if a caret left the ranges, or start a new undo group if the caret moved within them."""
        if not self._ranges or not self._view.is_valid():
            return
        if not self.contains_selection():
            self.clear()
        elif list(self._view.sel()) != self._selection:
            # Undo restores the selection from when the undo groups were marked, so mark them again at the new caret
            # position. Otherwise undoing edits made here would move the caret back to where linked editing started.
            self.glue()

    async def request(self, session: Session, point: int, version: int) -> None:
        """
        Request the linked editing ranges at the given point. Must be called on the asyncio thread.

        :param      version:  The change count of the view before the pending changes were sent to the server. The
                              text changes made since then are replayed when the response arrives.
        """
        params: LinkedEditingRangeParams = {**text_document_position_params(self._view, point)}
        request = session.request(Request.linkedEditingRange(params, self._view))
        response = await request
        if request.cancelled:
            return
        if isinstance(response, Error):
            debug("linkedEditingRange request failed:", response)
            response = None
        await run_on_main_thread(self._on_response, version, response)

    def _on_response(self, version: int, response: LinkedEditingRanges | None) -> None:
        """
        Start linked editing with the ranges of the response.

        The ranges of the response are for the view at the change count `version`. If the view changed since then, the
        changes are replayed to find the current ranges, as described in the class docstring. The response is ignored
        if the changes can't be replayed, if they edited more than one range, or if the caret is not in a range.

        :param      version:  The change count of the view that the ranges of the response are for.
        """
        view = self._view
        changes = self._changes_since(version)
        if not view.is_valid() or not response or changes is None:
            return
        selection = view.sel()
        if len(selection) != 1:
            return
        ranges = sorted(
            ((r['start']['line'], r['start']['character']), (r['end']['line'], r['end']['character']))
            for r in response['ranges']
        )
        if len(ranges) < 2:
            return
        if any(prev[1] >= curr[0] for prev, curr in zip(ranges, ranges[1:])):
            # Touching ranges are rejected too, because an insertion at their shared boundary would grow both ranges.
            debug("ignoring overlapping or touching linked editing ranges")
            return
        # The ranges are for the view before the recorded changes. Replay the changes to find the current ranges. This
        # is done with rows and UTF-16 columns, because the ranges can't be converted to offsets in the current view
        # before they are updated for the changes. `touched` collects the ranges that the user edited in the meantime.
        touched: set[int] = set()
        for change in changes:
            start = (change.a.row, change.a.col_utf16)
            end = (change.b.row, change.b.col_utf16)
            if not track_change(ranges, start, end, rowcol_shift(change), touched):
                return
        if len(touched) > 1:
            # It's unclear which of the edited ranges should be mirrored into the others.
            return
        regions = [sublime.Region(view.text_point_utf16(*a, clamp_column=True),
                                  view.text_point_utf16(*b, clamp_column=True)) for a, b in ranges]
        # The content of an edited range is mirrored into the other ranges, which must have the same content.
        if len({view.substr(r) for i, r in enumerate(regions) if i not in touched}) != 1:
            debug("ignoring linked editing ranges with different content")
            return
        if not any(r.contains(selection[0].b) for r in regions):
            return
        self.clear()
        self._word_pattern = DEFAULT_WORD_PATTERN
        if word_pattern := response.get('wordPattern'):
            try:
                self._word_pattern = re.compile(word_pattern)
            except re.error as ex:
                debug("cannot use word pattern", word_pattern, "for linked editing:", ex)
        self._ranges = tuple(regions)
        self._touched = touched
        self._draw()
        view.run_command("mark_undo_groups_for_gluing")
        self._selection = list(view.sel())
        if touched and not self._sync_pending:
            self._sync_pending = True
            self._sync()

    def _record(self, changes: list[sublime.TextChange], action: ChangeEventAction) -> None:
        """
        Record a batch of text changes for replaying them on a late response. Only the last `MAX_RECORDED_CHANGES`
        batches are kept, and a response for an older change count is ignored.
        """
        self._recorded_changes.append((self._view.change_count(), changes, action))
        if len(self._recorded_changes) > MAX_RECORDED_CHANGES:
            self._recorded_since = self._recorded_changes.pop(0)[0]

    def _changes_since(self, version: int) -> list[sublime.TextChange] | None:
        """
        Return the text changes made since the view had the given change count, or `None` if they are not all
        recorded or include an undo or redo.
        """
        if version < self._recorded_since:
            return None
        # Responses arrive in the order of their versions, so older changes are not needed anymore. The change count of
        # an entry is the one after its batch, so the batches made after `version` are those with a higher count.
        self._recorded_changes = [entry for entry in self._recorded_changes if entry[0] > version]
        self._recorded_since = version
        changes: list[sublime.TextChange] = []
        for _, batch, action in self._recorded_changes:
            if action in {ChangeEventAction.UNDO, ChangeEventAction.REDO}:
                return None
            changes.extend(batch)
        return changes

    def on_text_changed(self, changes: list[sublime.TextChange], action: ChangeEventAction) -> None:
        """Update the linked editing ranges for the given changes and schedule mirroring of the edits."""
        self._record(changes, action)
        if not self._ranges:
            return
        if action in {ChangeEventAction.UNDO, ChangeEventAction.REDO}:
            self.clear(glue=False)
            return
        ranges = [(r.a, r.b) for r in self._ranges]
        for change in changes:
            delta = len(change.str) - (change.b.pt - change.a.pt)
            if not track_change(ranges, change.a.pt, change.b.pt, lambda p, d=delta: p + d, self._touched):
                self.clear()
                return
        self._ranges = tuple(itertools.starmap(sublime.Region, ranges))
        self._selection = list(self._view.sel())
        self._draw()
        if not self._sync_pending:
            self._sync_pending = True
            # Running a text command from within `TextChangeListener.on_text_changed` would cause the changes of the
            # current callback to be reported again, so we defer it.
            sublime.set_timeout(self._sync)

    def _draw(self) -> None:
        prefs = userprefs()
        if not prefs.linked_editing_highlight_style:
            self._view.erase_regions(RegionKey.LINKED_EDITING)
            return
        _, flags = prefs.highlight_style_region_flags(prefs.linked_editing_highlight_style)
        # Ranges become empty when their whole content is deleted, and should stay visible then.
        flags |= sublime.RegionFlags.HIDE_ON_MINIMAP | sublime.RegionFlags.DRAW_EMPTY
        self._view.add_regions(RegionKey.LINKED_EDITING, list(self._ranges), scope=LINKED_EDITING_SCOPE, flags=flags)

    def _sync(self) -> None:
        touched = self._touched
        self._touched = set()
        view = self._view
        if not self._ranges or not view.is_valid():
            self._sync_pending = False
            return
        if not self.contains_selection():
            # An edit moved a caret out of the ranges, or there is another caret elsewhere. Caret movement caused by an
            # edit doesn't trigger `on_selection_modified`, so this needs to be checked here.
            self._sync_pending = False
            self.clear()
            return
        texts = [view.substr(r) for r in self._ranges]
        if len(set(texts)) > 1:
            if len(touched) != 1:
                self._sync_pending = False
                self.clear()
                return
            primary = touched.pop()
            text = texts[primary]
            if text and not self._word_pattern.fullmatch(text):
                # Linked editing stops when the content doesn't match the word pattern.
                self._sync_pending = False
                self.clear()
                return
            regions = [(r.a, r.b) for i, r in enumerate(self._ranges) if i != primary and texts[i] != text]
            # The ranges get updated through `on_text_changed`, which ST calls synchronously while the command runs.
            # Keep `_sync_pending` set in the meantime, so that the mirrored edits don't schedule another sync.
            view.run_command("lsp_apply_linked_edits", {"regions": regions, "text": text})
            self._touched.clear()
        self._sync_pending = False
        self._selection = list(view.sel())


class LspApplyLinkedEditsCommand(sublime_plugin.TextCommand):
    """Internal command that replaces the given regions with the same text."""

    def run(self, edit: sublime.Edit, regions: list[tuple[int, int]], text: str) -> None:
        for a, b in sorted(regions, reverse=True):
            self.view.replace(edit, sublime.Region(a, b), text)
