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
from typing import TYPE_CHECKING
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


def track_change(ranges: list[tuple[int, int]], start: int, end: int, delta: int, touched: set[int]) -> bool:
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

    :param      delta:    The change in length of the text, which positions at or after `end` move by.
    :param      touched:  The indices of the ranges that the change is inside of are added to this set.

    :returns:   `False` if the change partially overlaps a range, in which case the ranges are only partially updated
                and must not be used anymore.
    """
    for i, (a, b) in enumerate(ranges):
        if end < a or (end == a and start < end):
            # The change is before this range.
            ranges[i] = (a + delta, b + delta)
        elif start > b or (start == b and start < end):
            # The change is after this range.
            continue
        elif a <= start and end <= b:
            # The change is inside of this range. An insertion at a boundary of the range is considered to be inside,
            # so that the range grows.
            ranges[i] = (a, b + delta)
            touched.add(i)
        else:
            return False
    return True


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

    A response is ignored if the view changed after the request was sent, because its ranges may not match the view
    anymore. The edits that caused this trigger a new request.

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

    def clear(self, *, commit_undo: bool = True) -> None:
        """
        Stop linked editing.

        :param      commit_undo:  Whether to make the edits made while linked editing was active one undo step. Must
                                  be `False` after an undo or redo, because the marked undo groups were undone.
        """
        if not self._ranges:
            return
        self._ranges = ()
        self._touched.clear()
        if self._view.is_valid():
            self._view.erase_regions(RegionKey.LINKED_EDITING)
            if commit_undo:
                self._view.run_command("glue_marked_undo_groups")
            self._view.run_command("unmark_undo_groups_for_gluing")

    def commit_undo_group(self) -> None:
        """Make the edits made so far one undo step, and collect later edits into a new undo step."""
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
            self.commit_undo_group()

    async def request(self, session: Session, point: int, version: int) -> None:
        """
        Request the linked editing ranges at the given point. Must be called on the asyncio thread.

        :param      version:  The change count of the view that the request is for. The response is ignored if the
                              view changed since then.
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

        :param      version:  The change count of the view that the request was made for.
        """
        view = self._view
        if not view.is_valid() or not response or view.change_count() != version:
            return
        selection = view.sel()
        if len(selection) != 1:
            return
        regions = sorted((
            sublime.Region(view.text_point_utf16(r['start']['line'], r['start']['character'], clamp_column=True),
                           view.text_point_utf16(r['end']['line'], r['end']['character'], clamp_column=True))
            for r in response['ranges']
        ), key=lambda r: (r.a, r.b))
        if len(regions) < 2:
            return
        if any(prev.end() >= curr.begin() for prev, curr in zip(regions, regions[1:])):
            # Touching ranges are rejected too, because an insertion at their shared boundary would grow both ranges.
            debug("ignoring overlapping or touching linked editing ranges")
            return
        # An edit in one range is mirrored into the other ranges, which therefore must have the same content.
        if len({view.substr(r) for r in regions}) != 1:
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
        self._draw()
        view.run_command("mark_undo_groups_for_gluing")
        self._selection = list(view.sel())

    def on_text_changed(self, changes: list[sublime.TextChange], action: ChangeEventAction) -> None:
        """Update the linked editing ranges for the given changes and schedule mirroring of the edits."""
        if not self._ranges:
            return
        if action in {ChangeEventAction.UNDO, ChangeEventAction.REDO}:
            self.clear(commit_undo=False)
            return
        ranges = [(r.a, r.b) for r in self._ranges]
        for change in changes:
            delta = len(change.str) - (change.b.pt - change.a.pt)
            if not track_change(ranges, change.a.pt, change.b.pt, delta, self._touched):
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
