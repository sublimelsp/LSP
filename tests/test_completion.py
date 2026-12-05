from __future__ import annotations

from .setup import TextDocumentTestCase
from copy import deepcopy
from LSP.plugin.completion import completion_item_trigger
from LSP.plugin.completion import completion_trigger_info
from LSP.plugin.completion import completion_with_defaults
from LSP.plugin.completion import CompletionTriggerInfo
from LSP.plugin.completion import format_completion
from LSP.plugin.completion import LspSelectCompletionCommand
from LSP.protocol import CompletionItem
from LSP.protocol import CompletionItemDefaults
from LSP.protocol import CompletionItemKind
from LSP.protocol import CompletionItemLabelDetails
from LSP.protocol import CompletionItemTag
from LSP.protocol import InsertTextFormat
from typing import Any
from unittest import TestCase
from unittest.mock import patch
import asyncio
import json
import sublime

additional_edits = {
    'label': 'asdf',
    'additionalTextEdits': [
        {
            'range': {
                'start': {
                    'line': 0,
                    'character': 0
                },
                'end': {
                    'line': 0,
                    'character': 0
                }
            },
            'newText': 'import asdf;\n'
        }
    ]
}


class CompletionsTestsBase(TextDocumentTestCase):
    def init_view_settings(self) -> None:
        super().init_view_settings()
        assert self.view
        self.view.settings().set("auto_complete_selector", "text.plain")

    def type(self, text: str) -> None:
        self.view.run_command('append', {'characters': text})
        self.view.run_command('move_to', {'to': 'eol'})

    def move_cursor(self, row: int, col: int) -> None:
        point = self.view.text_point(row, col)
        # move cursor to point
        s = self.view.sel()
        s.clear()
        s.add(point)

    async def wait_until_auto_complete_is_visible(self) -> None:
        await self.wait_until(self.view.is_auto_complete_visible)

    async def commit_completion(self, commit_completion_command: str = "commit_completion") -> None:
        # The completion is applied by the "lsp_select_completion" command. When the item is resolved, its additional
        # text edits are applied later, when the response arrives. Neither a change of the change count nor a
        # "textDocument/didChange" notification can tell when that has happened, because ST's KEEP_PREFIX rollback
        # modifies the buffer too, so wait for the methods themselves.
        applied = False
        resolving = False
        resolved = False
        original_run = LspSelectCompletionCommand.run
        original_resolve_later = LspSelectCompletionCommand._resolve_later
        original_apply_resolved = LspSelectCompletionCommand._apply_resolved

        def run(command: LspSelectCompletionCommand, *args: Any, **kwargs: Any) -> None:
            nonlocal applied
            original_run(command, *args, **kwargs)
            applied = True

        def resolve_later(command: LspSelectCompletionCommand, *args: Any, **kwargs: Any) -> None:
            nonlocal resolving
            resolving = True
            original_resolve_later(command, *args, **kwargs)

        async def apply_resolved(command: LspSelectCompletionCommand, *args: Any, **kwargs: Any) -> None:
            nonlocal resolved
            await original_apply_resolved(command, *args, **kwargs)
            resolved = True

        with patch.object(LspSelectCompletionCommand, 'run', run), \
                patch.object(LspSelectCompletionCommand, '_resolve_later', resolve_later), \
                patch.object(LspSelectCompletionCommand, '_apply_resolved', apply_resolved):
            await self.wait_until_auto_complete_is_visible()
            self.view.run_command(commit_completion_command)
            await self.wait_until(lambda: applied and (resolved or not resolving))

    async def select_completion(self) -> None:
        self.view.run_command('auto_complete')
        await self.commit_completion()

    async def shift_select_completion(self) -> None:
        self.view.run_command('auto_complete')
        await self.commit_completion("lsp_commit_completion_with_opposite_insert_mode")

    def read_file(self) -> str:
        return self.view.substr(sublime.Region(0, self.view.size()))

    async def verify(self, *, completion_items: list[dict[str, Any]], insert_text: str, expected_text: str) -> None:
        if insert_text:
            self.type(insert_text)
            await self.await_message("textDocument/didChange")
        await self.mock_response("textDocument/completion", completion_items)
        await self.select_completion()
        await self.await_message("textDocument/completion")
        await self.await_message("textDocument/didChange")
        self.assertEqual(self.read_file(), expected_text)


class QueryCompletionsTests(CompletionsTestsBase):
    async def test_none(self) -> None:
        await self.mock_response("textDocument/completion", None)
        self.view.run_command('auto_complete')
        await self.wait_until_auto_complete_is_visible()

    async def test_simple_label(self) -> None:
        await self.verify(
            completion_items=[{'label': 'asdf'}, {'label': 'efcgh'}],
            insert_text='',
            expected_text='asdf')

    async def test_replaces_typed_prefix_as_long_as_the_trigger(self) -> None:
        # Completions are queried after the last keystroke, as happens after a re-query when typing while a slow
        # completion request is pending. The typed "edit" must be replaced even though it's as long as the trigger.
        await self.verify(
            completion_items=[{'label': 'Edit'}],
            insert_text='sublime.edit',
            expected_text='sublime.Edit')

    async def test_prefer_insert_text_over_label(self) -> None:
        await self.verify(
            completion_items=[{"label": "Label text", "insertText": "Insert text"}],
            insert_text='',
            expected_text='Insert text')

    async def test_prefer_text_edit_over_insert_text(self) -> None:
        await self.verify(
            completion_items=[{
                "label": "Label text",
                "insertText": "Insert text",
                "textEdit": {
                    "newText": "Text edit",
                    "range": {
                        "end": {
                            "character": 5,
                            "line": 0
                        },
                        "start": {
                            "character": 0,
                            "line": 0
                        }
                    }
                }
            }],
            insert_text='',
            expected_text='Text edit')

    async def test_simple_insert_text(self) -> None:
        await self.verify(
            completion_items=[{'label': 'asdf', 'insertText': 'asdf()'}],
            insert_text="a",
            expected_text='asdf()')

    async def test_var_prefix_using_label(self) -> None:
        await self.verify(completion_items=[{'label': '$what'}], insert_text="$", expected_text="$what")

    async def test_var_prefix_added_in_insertText(self) -> None:
        """
        https://github.com/sublimelsp/LSP/issues/294.

        User types '$env:U', server replaces '$env:U' with '$env:USERPROFILE'
        """
        await self.verify(
            completion_items=[{
                'filterText': '$env:USERPROFILE',
                'insertText': '$env:USERPROFILE',
                'sortText': '0006USERPROFILE',
                'label': 'USERPROFILE',
                'additionalTextEdits': None,
                'data': None,
                'kind': 6,
                'command': None,
                'textEdit': {
                    'newText': '$env:USERPROFILE',
                    'range': {
                        'end': {'line': 0, 'character': 6},
                        'start': {'line': 0, 'character': 0}
                    }
                },
                'commitCharacters': None,
                'range': None,
                'documentation': None
            }],
            insert_text="$env:U",
            expected_text="$env:USERPROFILE")

    async def test_pure_insertion_text_edit(self) -> None:
        """
        https://github.com/sublimelsp/LSP/issues/368.

        User types '$so', server returns pure insertion completion 'meParam', completing it to '$someParam'.

        THIS TEST FAILS
        """
        await self.verify(
            completion_items=[{
                'textEdit': {
                    'newText': 'meParam',
                    'range': {
                        'end': {'character': 4, 'line': 0},
                        'start': {'character': 4, 'line': 0}  # pure insertion!
                    }
                },
                'label': '$someParam',
                'data': None,
                'command': None,
                'detail': 'null',
                'insertText': None,
                'additionalTextEdits': None,
                'sortText': None,
                'documentation': None,
                'kind': 6
            }],
            insert_text="$so",
            expected_text="$someParam")

    async def test_space_added_in_label(self) -> None:
        """Clangd: label=" const", insertText="const" (https://github.com/sublimelsp/LSP/issues/368)."""
        await self.verify(
            completion_items=[{
                "label": " const",
                "sortText": "3f400000const",
                "kind": 14,
                "textEdit": {
                    "newText": "const",
                    "range": {
                        "end": {
                            "character": 1,
                            "line": 0
                        },
                        "start": {
                            "character": 3,
                            "line": 0
                        }
                    }
                },
                "insertTextFormat": InsertTextFormat.Snippet,
                "insertText": "const",
                "filterText": "const",
                "score": 6
            }],
            insert_text=' co',
            expected_text=" const")  # NOT 'const'

    async def test_dash_missing_from_label(self) -> None:
        """
        Powershell: label="UniqueId", trigger="-UniqueIdd, text to be inserted = "-UniqueId".

        (https://github.com/sublimelsp/LSP/issues/572)
        """
        await self.verify(
            completion_items=[{
                "filterText": "-UniqueId",
                "documentation": None,
                "textEdit": {
                    "range": {
                        "start": {"character": 0, "line": 0},
                        "end": {"character": 1, "line": 0}
                    },
                    "newText": "-UniqueId"
                },
                "commitCharacters": None,
                "command": None,
                "label": "UniqueId",
                "insertText": "-UniqueId",
                "additionalTextEdits": None,
                "data": None,
                "range": None,
                "insertTextFormat": InsertTextFormat.PlainText,
                "sortText": "0001UniqueId",
                "kind": 6,
                "detail": "[string[]]"
            }],
            insert_text="u",
            expected_text="-UniqueId")

    async def test_edit_before_cursor(self) -> None:
        """https://github.com/sublimelsp/LSP/issues/536."""
        await self.verify(
            completion_items=[{
                'insertTextFormat': 2,
                'data': {
                    'symbol': 'example/Foo#myFunction().',
                    'target': 'file:/home/ayoub/workspace/testproject/?id=root'
                },
                'detail': 'override def myFunction(): Unit',
                'sortText': '00000',
                'filterText': 'override def myFunction',  # the filterText is tricky here
                'preselect': True,
                'label': 'override def myFunction(): Unit',
                'kind': 2,
                'additionalTextEdits': [],
                'textEdit': {
                    'newText': 'override def myFunction(): Unit = ${0:???}',
                    'range': {
                        'start': {
                            'line': 0,
                            'character': 0
                        },
                        'end': {
                            'line': 0,
                            'character': 7
                        }
                    }
                }
            }],
            insert_text='def myF',
            expected_text='override def myFunction(): Unit = ???')

    async def test_edit_after_nonword(self) -> None:
        """https://github.com/sublimelsp/LSP/issues/645."""
        await self.verify(
            completion_items=[{
                "textEdit": {
                    "newText": "apply($0)",
                    "range": {
                        "end": {
                            "line": 0,
                            "character": 5
                        },
                        "start": {
                            "line": 0,
                            "character": 5
                        }
                    }
                },
                "label": "apply[A](xs: A*): List[A]",
                "sortText": "00000",
                "preselect": True,
                "insertTextFormat": InsertTextFormat.Snippet,
                "filterText": "apply",
                "data": {
                    "symbol": "scala/collection/immutable/List.apply().",
                    "target": "file:/home/user/workspace/testproject/?id=root"
                },
                "kind": 2
            }],
            insert_text="List.",
            expected_text='List.apply()')

    async def test_filter_text_is_not_a_prefix_of_label(self) -> None:
        """
        Metals: "Implement all members".

        The filterText is 'e', so when the user types 'e', one of the completion items should be
        "Implement all members".

        VSCode doesn't show the filterText in this case; it'll only show "Implement all members".
        c.f. https://github.com/microsoft/language-server-protocol/issues/898#issuecomment-593968008

        In SublimeText, we always show the filterText (a.k.a. trigger).

        This is one of the more confusing and contentious completion items.

        https://github.com/sublimelsp/LSP/issues/771
        """
        await self.verify(
            completion_items=[{
                "label": "Implement all members",
                "kind": 12,
                "sortText": "00002",
                "filterText": "e",
                "insertTextFormat": InsertTextFormat.Snippet,
                "textEdit": {
                    "range": {
                        "start": {"line": 0, "character": 0},
                        "end": {"line": 0, "character": 1}
                    },
                    "newText": "def foo: Int \u003d ${0:???}\n   def boo: Int \u003d ${0:???}"
                },
                "data": {
                    "target": "file:/Users/ckipp/Documents/scala-workspace/test-project/?id\u003droot",
                    "symbol": "local6"
                }
            }],
            insert_text='e',
            expected_text='def foo: Int \u003d ???\n   def boo: Int \u003d ???')

    async def test_additional_edits_if_session_has_the_resolve_capability(self) -> None:
        completion_item = {
            'label': 'asdf'
        }
        await self.mock_response("completionItem/resolve", {
            'label': 'asdf',
            'additionalTextEdits': [
                {
                    'range': {
                        'start': {
                            'line': 0,
                            'character': 0
                        },
                        'end': {
                            'line': 0,
                            'character': 0
                        }
                    },
                    'newText': 'import asdf;\n'
                }
            ]
        })
        await self.verify(
            completion_items=[completion_item],
            insert_text='',
            expected_text='import asdf;\nasdf')

    async def test_resolve_is_sent_before_the_change(self) -> None:
        methods: list[str] = []
        original_send_payload = self.session.send_payload

        async def send_payload(payload: Any) -> None:
            if method := payload.get('method'):
                methods.append(method)
            await original_send_payload(payload)

        self.session.send_payload = send_payload  # type: ignore[method-assign]
        self.addCleanup(delattr, self.session, 'send_payload')
        await self.mock_response("textDocument/completion", [{'label': 'asdf'}])
        await self.mock_response("completionItem/resolve", {'label': 'asdf'})
        await self.select_completion()
        self.assertEqual(self.read_file(), 'asdf')
        # The change made by the completion is sent after the user stopped typing.
        await self.wait_until(lambda: 'textDocument/didChange' in methods)
        # The server resolves the item against the document that it computed the completions for.
        self.assertLess(methods.index('completionItem/resolve'), methods.index('textDocument/didChange'))

    async def test_typing_while_resolving(self) -> None:
        self.type('fo;')
        self.move_cursor(0, 2)
        await self.await_message("textDocument/didChange")
        original_apply_resolved = LspSelectCompletionCommand._apply_resolved

        async def apply_resolved(command: LspSelectCompletionCommand, *args: Any, **kwargs: Any) -> None:
            # The user types after committing the completion, while the item is being resolved.
            command.view.run_command('insert', {'characters': '.'})
            await original_apply_resolved(command, *args, **kwargs)

        await self.mock_response("textDocument/completion", [{
            'label': 'foo',
            'textEdit': {
                'newText': 'foo',
                'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 2}}
            }
        }])
        await self.mock_response("completionItem/resolve", {
            'label': 'foo',
            'additionalTextEdits': [
                {
                    'newText': 'import foo\n',
                    'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 0}}
                },
            ]
        })
        with patch.object(LspSelectCompletionCommand, '_apply_resolved', apply_resolved):
            await self.select_completion()
        # The completion was applied before the user typed, and the additional text edit before it.
        self.assertEqual(self.read_file(), 'import foo\nfoo.;')

    async def test_resolved_additional_edits_after_the_completion_are_dropped(self) -> None:
        self.type('fo\nbar')
        self.move_cursor(0, 2)
        await self.await_message("textDocument/didChange")
        await self.mock_response("textDocument/completion", [{
            'label': 'foo',
            'textEdit': {
                'newText': 'foo',
                'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 2}}
            }
        }])
        await self.mock_response("completionItem/resolve", {
            'label': 'foo',
            'additionalTextEdits': [
                {
                    'newText': 'import foo\n',
                    'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 0}}
                },
                {
                    'newText': 'x',
                    'range': {'start': {'line': 1, 'character': 0}, 'end': {'line': 1, 'character': 0}}
                },
            ]
        })
        await self.select_completion()
        # The edit after the completion is dropped, because its position refers to the document before the completion.
        self.assertEqual(self.read_file(), 'import foo\nfoo\nbar')

    async def test_prefix_should_include_the_dollar_sign(self) -> None:
        await self.mock_response(
            'textDocument/completion',
            {
                "items":
                [
                    {
                        "label": "$hello",
                        "textEdit":
                        {
                            "newText": "$hello",
                            "range": {"end": {"line": 2, "character": 3}, "start": {"line": 2, "character": 0}}
                        },
                        "data": 2369386987913238,
                        "detail": "int",
                        "kind": 6,
                        "sortText": "$hello"
                    }
                ],
                "isIncomplete": False
            })

        self.type('<?php\n$hello = "world";\n$he\n?>\n')
        # move cursor after `$he|`
        self.move_cursor(2, 3)
        await self.select_completion()
        await self.await_message('textDocument/completion')

        self.assertEqual(self.read_file(), '<?php\n$hello = "world";\n$hello\n?>\n')

    async def test_fuzzy_match_plaintext_insert_text(self) -> None:
        await self.verify(
            completion_items=[{
                'insertTextFormat': 1,
                'label': 'aaba',
                'insertText': 'aaca'
            }],
            insert_text='aa',
            expected_text='aaca')

    async def test_fuzzy_match_plaintext_text_edit(self) -> None:
        await self.verify(
            completion_items=[{
                'insertTextFormat': 1,
                'label': 'aaba',
                'textEdit': {
                    'newText': 'aaca',
                    'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 3}}}
            }],
            insert_text='aab',
            expected_text='aaca')

    async def test_fuzzy_match_snippet_insert_text(self) -> None:
        await self.verify(
            completion_items=[{
                'insertTextFormat': 2,
                'label': 'aaba',
                'insertText': 'aaca'
            }],
            insert_text='aab',
            expected_text='aaca')

    async def test_fuzzy_match_snippet_text_edit(self) -> None:
        await self.verify(
            completion_items=[{
                'insertTextFormat': 2,
                'label': 'aaba',
                'textEdit': {
                    'newText': 'aaca',
                    'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 3}}}
            }],
            insert_text='aab',
            expected_text='aaca')

    async def verify_multi_cursor(self, completion: dict[str, Any]) -> None:
        """
        Check whether `fd` gets replaced by `fmod` when the cursor is at `fd|`.
        Turning the `d` into an `m` is an important part of the test.
        """
        self.type('fd\nfd\nfd')
        selection = self.view.sel()
        selection.clear()
        selection.add(sublime.Region(2, 2))
        selection.add(sublime.Region(5, 5))
        selection.add(sublime.Region(8, 8))
        self.assertEqual(len(selection), 3)
        for region in selection:
            self.assertEqual(self.view.substr(self.view.line(region)), "fd")
        await self.mock_response("textDocument/completion", [completion])
        await self.select_completion()
        await self.await_message("textDocument/completion")
        self.assertEqual(self.read_file(), 'fmod()\nfmod()\nfmod()')

    async def test_multi_cursor_plaintext_insert_text(self) -> None:
        await self.verify_multi_cursor({
            'insertTextFormat': 1,
            'label': 'fmod(a, b)',
            'insertText': 'fmod()'
        })

    async def test_multi_cursor_plaintext_text_edit(self) -> None:
        await self.verify_multi_cursor({
            'insertTextFormat': 1,
            'label': 'fmod(a, b)',
            'textEdit': {
                'newText': 'fmod()',
                'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 2}}
            }
        })

    async def test_multi_cursor_snippet_insert_text(self) -> None:
        await self.verify_multi_cursor({
            'insertTextFormat': 2,
            'label': 'fmod(a, b)',
            'insertText': 'fmod($0)'
        })

    async def test_multi_cursor_snippet_text_edit(self) -> None:
        await self.verify_multi_cursor({
            'insertTextFormat': 2,
            'label': 'fmod(a, b)',
            'textEdit': {
                'newText': 'fmod($0)',
                'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 2}}
            }
        })

    async def test_nontrivial_text_edit_removal(self) -> None:
        self.type('#include <u>')
        self.move_cursor(0, 11)  # Put the cursor inbetween 'u' and '>'
        await self.mock_response("textDocument/completion", [{
            'filterText': 'uchar.h>',
            'label': ' uchar.h>',
            'textEdit': {
                # This range should remove "u>" and then insert "uchar.h>"
                'range': {'start': {'line': 0, 'character': 10}, 'end': {'line': 0, 'character': 12}},
                'newText': 'uchar.h>'
            },
            'insertText': 'uchar.h>',
            'kind': 17,
            'insertTextFormat': 2
        }])
        await self.select_completion()
        await self.await_message("textDocument/completion")
        self.assertEqual(self.read_file(), '#include <uchar.h>')

    async def test_nontrivial_text_edit_removal_with_buffer_modifications_clangd(self) -> None:
        self.type('#include <u>')
        self.move_cursor(0, 11)  # Put the cursor inbetween 'u' and '>'
        await self.mock_response("textDocument/completion", [{
            'filterText': 'uchar.h>',
            'label': ' uchar.h>',
            'textEdit': {
                # This range should remove "u>" and then insert "uchar.h>"
                'range': {'start': {'line': 0, 'character': 10}, 'end': {'line': 0, 'character': 12}},
                'newText': 'uchar.h>'
            },
            'insertText': 'uchar.h>',
            'kind': 17,
            'insertTextFormat': 2
        }])
        self.view.run_command('auto_complete')  # show the AC widget
        await self.await_message("textDocument/completion")
        await asyncio.sleep(0.1)
        self.view.run_command('insert', {'characters': 'c'})  # type characters
        await asyncio.sleep(0.1)
        self.view.run_command('insert', {'characters': 'h'})  # while the AC widget
        await asyncio.sleep(0.1)
        self.view.run_command('insert', {'characters': 'a'})  # is visible
        await asyncio.sleep(0.1)
        # Commit the completion. The buffer has been modified in the meantime, so the old text edit that says to
        # remove "u>" is invalid. The code in completion.py must be able to handle this.
        await self.commit_completion()
        self.assertEqual(self.read_file(), '#include <uchar.h>')

    async def test_nontrivial_text_edit_removal_with_buffer_modifications_json(self) -> None:
        self.type('{"k"}')
        self.move_cursor(0, 3)  # Put the cursor inbetween 'k' and '"'
        await self.mock_response("textDocument/completion", [{
            'kind': 10,
            'documentation': 'Array of single or multiple keys',
            'insertTextFormat': 2,
            'label': 'keys',
            'textEdit': {
                # This range should remove '"k"' and then insert '"keys": []'
                'range': {'start': {'line': 0, 'character': 1}, 'end': {'line': 0, 'character': 4}},
                'newText': '"keys": [$1]'
            },
            "filterText": '"keys"',
            "insertText": 'keys": [$1]'
        }])
        self.view.run_command('auto_complete')  # show the AC widget
        await self.await_message("textDocument/completion")
        await asyncio.sleep(0.1)
        self.view.run_command('insert', {'characters': 'e'})  # type characters
        await asyncio.sleep(0.1)
        self.view.run_command('insert', {'characters': 'y'})  # while the AC widget is open
        await asyncio.sleep(0.1)
        # Commit the completion. The buffer has been modified in the meantime, so the old text edit that says to
        # remove '"k"' is invalid. The code in completion.py must be able to handle this.
        await self.commit_completion()
        self.assertEqual(self.read_file(), '{"keys": []}')

    async def test_text_edit_plaintext_with_multiple_lines_indented(self) -> None:
        self.type("\t\n\t")
        self.move_cursor(1, 2)
        await self.mock_response("textDocument/completion", [{
            'label': 'a',
            'textEdit': {
                'range': {'start': {'line': 1, 'character': 4}, 'end': {'line': 1, 'character': 4}},
                'newText': 'a\n\tb'
            },
            'insertTextFormat': InsertTextFormat.PlainText
        }])
        await self.select_completion()
        await self.await_message("textDocument/completion")
        # the "b" should be intended one level deeper
        self.assertEqual(self.read_file(), '\t\n\ta\n\t\tb')

    async def test_insert_insert_mode(self) -> None:
        self.type('{{ title }}')
        self.move_cursor(0, 5)  # Put the cursor inbetween 'i' and 't'
        await self.mock_response("textDocument/completion", [{
           'label': 'title',
           'textEdit': {
                'newText': 'title',
                'insert': {'start': {'line': 0, 'character': 3}, 'end': {'line': 0, 'character': 5}},
                'replace': {'start': {'line': 0, 'character': 3}, 'end': {'line': 0, 'character': 8}}
            }
        }])
        await self.select_completion()
        await self.await_message("textDocument/completion")
        self.assertEqual(self.read_file(), '{{ titletle }}')

    async def test_replace_insert_mode(self) -> None:
        self.type('{{ title }}')
        self.move_cursor(0, 4)  # Put the cursor inbetween 't' and 'i'
        await self.mock_response("textDocument/completion", [{
           'label': 'turtle',
           'textEdit': {
                'newText': 'turtle',
                'insert': {'start': {'line': 0, 'character': 3}, 'end': {'line': 0, 'character': 4}},
                'replace': {'start': {'line': 0, 'character': 3}, 'end': {'line': 0, 'character': 8}}
            }
        }])
        await self.shift_select_completion()  # commit the opposite insert mode
        await self.await_message("textDocument/completion")
        self.assertEqual(self.read_file(), '{{ turtle }}')

    def test_show_deprecated_flag(self) -> None:
        item_with_deprecated_flag: CompletionItem = {
            "label": 'hello',
            "kind": CompletionItemKind.Method,
            "deprecated": True
        }
        formatted_completion_item = format_completion(item_with_deprecated_flag, 0, False, "", {}, self.view.id())
        self.assertIn("DEPRECATED", formatted_completion_item.annotation)

    def test_show_deprecated_tag(self) -> None:
        item_with_deprecated_tags: CompletionItem = {
            "label": 'hello',
            "kind": CompletionItemKind.Method,
            "tags": [CompletionItemTag.Deprecated]
        }
        formatted_completion_item = format_completion(item_with_deprecated_tags, 0, False, "", {}, self.view.id())
        self.assertIn("DEPRECATED", formatted_completion_item.annotation)

    async def test_strips_carriage_return_in_insert_text(self) -> None:
        await self.verify(
            completion_items=[{
                'label': 'greeting',
                'insertText': 'hello\r\nworld'
            }],
            insert_text='',
            expected_text='hello\nworld')

    async def test_strips_carriage_return_in_text_edit(self) -> None:
        await self.verify(
            completion_items=[{
                'label': 'greeting',
                'textEdit': {
                    'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 0}},
                    'newText': 'hello\r\nworld'
                }
            }],
            insert_text='',
            expected_text='hello\nworld')

    def test_label_details_with_filter_text(self) -> None:

        def check(
            resolve_support: bool,
            expected_regex: str,
            label: str,
            label_details: CompletionItemLabelDetails | None
        ) -> None:
            lsp: CompletionItem = {"label": label, "filterText": "force_label_to_go_into_st_detail_field"}
            if label_details is not None:
                lsp["labelDetails"] = label_details
            native = format_completion(lsp, 0, resolve_support, "", {}, self.view.id())
            self.assertRegex(native.details, expected_regex)

        check(
            resolve_support=False,
            expected_regex=r"^f$",
            label="f",
            label_details=None
        )
        check(
            resolve_support=False,
            expected_regex=r"^f\(X&amp; x\)$",
            label="f",
            label_details={"detail": "(X& x)"}
        )
        check(
            resolve_support=False,
            expected_regex=r"^f\(X&amp; x\)$",
            label="f",
            label_details={"detail": "(X& x)", "description": "does things"}
        )
        check(
            resolve_support=True,
            expected_regex=r"^<a href='subl:lsp_run_text_command_helper {\S+}'>More</a> \| f$",
            label="f",
            label_details=None
        )
        check(
            resolve_support=True,
            expected_regex=r"^<a href='subl:lsp_run_text_command_helper {\S+}'>More</a> \| f\(X&amp; x\)$",
            label="f",
            label_details={"detail": "(X& x)"}
        )
        check(
            resolve_support=True,
            expected_regex=r"^<a href='subl:lsp_run_text_command_helper {\S+}'>More</a> \| f\(X&amp; x\)$",
            label="f",
            label_details={"detail": "(X& x)", "description": "does things"}
        )

    def test_label_details_without_filter_text(self) -> None:

        def check(
            resolve_support: bool,
            expected_regex: str,
            label: str,
            label_details: CompletionItemLabelDetails | None
        ) -> None:
            lsp: CompletionItem = {"label": label}
            if label_details is not None:
                lsp["labelDetails"] = label_details
            native = format_completion(lsp, 0, resolve_support, "", {}, self.view.id())
            self.assertRegex(native.trigger, expected_regex)

        check(
            resolve_support=False,
            expected_regex=r"^f$",
            label="f",
            label_details=None
        )
        check(
            resolve_support=False,
            expected_regex=r"^f\(X& x\)$",
            label="f",
            label_details={"detail": "(X& x)"}
        )
        check(
            resolve_support=False,
            expected_regex=r"^f\(X& x\)$",
            label="f",
            label_details={"detail": "(X& x)", "description": "does things"}
        )


class QueryCompletionsNoResolverTests(CompletionsTestsBase):
    """
    The difference between QueryCompletionsTests and QueryCompletionsNoResolverTests
    is that QueryCompletionsTests has the completion item resolve capability enabled
    and the QueryCompletionsNoResolverTests has the resolve capability disabled.
    """

    @classmethod
    def get_test_server_capabilities(cls) -> dict:
        capabilities = deepcopy(super().get_test_server_capabilities())
        capabilities['capabilities']['completionProvider']['resolveProvider'] = False
        return capabilities

    async def test_additional_edits_if_session_does_not_have_the_resolve_capability(self) -> None:
        completion_item = {
            'label': 'ghjk',
            'additionalTextEdits': [
                {
                    'range': {
                        'start': {
                            'line': 0,
                            'character': 0
                        },
                        'end': {
                            'line': 0,
                            'character': 0
                        }
                    },
                    'newText': 'import ghjk;\n'
                }
            ]
        }
        await self.verify(
            completion_items=[completion_item],
            insert_text='',
            expected_text='import ghjk;\nghjk')


class ItemDefaultTests(TestCase):
    def test_respects_defaults_for_completion(self) -> None:
        item: CompletionItem = {
            'label': 'Hello'
        }
        item_defaults: CompletionItemDefaults = {
            'editRange': {
                'start': {'character': 0, 'line': 0},
                'end': {'character': 0, 'line': 0},
            },
            'insertTextFormat': InsertTextFormat.PlainText,
            'data': ['1', '2']
        }
        expected: CompletionItem = {
            'label': 'Hello',
            'textEdit': {
                'newText': 'Hello',
                'range': {
                    'start': {'character': 0, 'line': 0},
                    'end': {'character': 0, 'line': 0}
                }
            },
            'insertTextFormat': InsertTextFormat.PlainText,
            'data': ['1', '2']
        }
        self.assertEqual(completion_with_defaults(item, item_defaults), expected)

    def test_defaults_should_not_override_completion_fields_if_present(self) -> None:
        item: CompletionItem = {
            'label': 'Hello',
            'textEdit': {
                'newText': 'Hello',
                'range': {
                    'start': {'character': 0, 'line': 0},
                    'end': {'character': 0, 'line': 0}
                }
            },
            'insertTextFormat': InsertTextFormat.PlainText,
            'data': ['1', '2']
        }
        item_defaults: CompletionItemDefaults = {
            'editRange': {
                'insert': {
                    'start': {'character': 0, 'line': 0},
                    'end': {'character': 0, 'line': 0},
                },
                'replace': {
                    'start': {'character': 0, 'line': 0},
                    'end': {'character': 0, 'line': 0},
                },
            },
            'insertTextFormat': InsertTextFormat.Snippet,
            'data': ['3', '4']
        }
        expected: CompletionItem = {
            'label': 'Hello',
            'textEdit': {
                'newText': 'Hello',
                'range': {
                    'start': {'character': 0, 'line': 0},
                    'end': {'character': 0, 'line': 0}
                }
            },
            'insertTextFormat': InsertTextFormat.PlainText,
            'data': ['1', '2']
        }
        self.assertEqual(completion_with_defaults(item, item_defaults), expected)

    def test_conversion_of_edit_range_to_text_edit_when_it_includes_insert_replace_fields(self) -> None:
        item: CompletionItem = {
            'label': 'Hello',
            'textEditText': 'Text to insert'
        }
        item_defaults: CompletionItemDefaults = {
            'editRange': {
                'insert': {
                    'start': {'character': 0, 'line': 0},
                    'end': {'character': 0, 'line': 0},
                },
                'replace': {
                    'start': {'character': 0, 'line': 0},
                    'end': {'character': 5, 'line': 0},
                },
            },
        }
        expected: CompletionItem = {
            'label': 'Hello',
            'textEditText': 'Text to insert',
            'textEdit': {
                'newText': 'Text to insert',  # this text will be inserted
                'insert': {
                    'start': {'character': 0, 'line': 0},
                    'end': {'character': 0, 'line': 0},
                },
                'replace': {
                    'start': {'character': 0, 'line': 0},
                    'end': {'character': 5, 'line': 0},
                },
            }
        }
        self.assertEqual(completion_with_defaults(item, item_defaults), expected)


class FormatCompletionsUnitTests(TestCase):

    def _verify_completion(
        self, payload: CompletionItem, trigger: str, annotation: str = '', details: str = ''
    ) -> None:
        item = format_completion(
            payload, index=0, can_resolve_completion_items=False, session_name='abc', item_defaults={}, view_id=0)
        self.assertEqual(item.trigger, trigger)
        # "lsp_select_completion" recomputes the trigger with this function, so it must match.
        self.assertEqual(completion_item_trigger(payload), trigger)
        self.assertEqual(item.annotation, annotation)
        self.assertEqual(item.details, details)
        # All items are committed with KEEP_PREFIX, and the prefix is removed by "lsp_select_completion".
        self.assertEqual(item.flags, sublime.CompletionItemFlags.KEEP_PREFIX)

    def test_command_arguments(self) -> None:
        item = format_completion(
            {"label": "key"}, index=3, can_resolve_completion_items=False, session_name='abc', item_defaults={},
            view_id=0)
        command, args = item.completion.split(' ', 1)
        self.assertEqual(command, 'lsp_select_completion')
        self.assertEqual(json.loads(args), {"index": 3, "session_name": "abc"})

    def test_empty_label_with_filter_text(self) -> None:
        # No empty segment is added to the details for the empty label.
        self._verify_completion(
            {
                "label": "",
                "filterText": "foo",
                "detail": "bar",
                "labelDetails": {
                    "description": "baz"
                },
            },
            trigger='foo',
            annotation='baz',
            details='bar'
        )

    def test_label(self) -> None:
        self._verify_completion(
            {
                "label": "banner?",
            },
            trigger='banner?',
        )

    def test_detail(self) -> None:
        self._verify_completion(
            {
                "detail": "typescript",
                "label": "readConfigFile",
            },
            trigger='readConfigFile',
            annotation='typescript'
        )

    def test_label_details(self) -> None:
        self._verify_completion(
            {
                "label": "banner?",
                "labelDetails": {
                    "detail": "()"
                },
            },
            trigger='banner?()',
        )

    def test_label_details_2(self) -> None:
        self._verify_completion(
            {
                "label": "NaiveDateTime",
                "labelDetails": {
                    "detail": "struct",
                    "description": "NaiveDateTime"
                },
            },
            trigger='NaiveDateTime',
            annotation='NaiveDateTime',
            details='struct'
        )

    def test_label_details_3(self) -> None:
        self._verify_completion(
            {
                "label": "NaiveDateTime",
                "labelDetails": {
                    "detail": " struct",
                    "description": "NaiveDateTime"
                },
            },
            trigger='NaiveDateTime struct',
            annotation='NaiveDateTime'
        )

    def test_label_details_4(self) -> None:
        # More relevant "labelDetails.description" ends up in the annotation rather than "detail".
        self._verify_completion(
            {
                "detail": "Auto-import",
                "label": "escape",
                "labelDetails": {
                    "description": "html"
                },
            },
            trigger='escape',
            annotation='html',
            details='Auto-import',
        )

    def test_label_details_5(self) -> None:
        # filterText overrides label if doesn't match label+labelDetails.detail
        self._verify_completion(
            {
                "detail": "Auto-import",
                "filterText": "escapeNew",
                "label": "escape",
                "labelDetails": {
                    "detail": "(str)",
                },
            },
            trigger='escapeNew',
            annotation='Auto-import',
            details='escape(str)',
        )

    def test_filter_text_1(self) -> None:
        self._verify_completion(
            {
                "filterText": "banner",
                "label": "banner?",
            },
            trigger='banner?',
        )

    def test_filter_text_2(self) -> None:
        self._verify_completion(
            {
                "filterText": ".$attrs",
                "label": "$attrs",
            },
            trigger='.$attrs',
            details='$attrs'
        )

    def test_filter_text_3(self) -> None:
        self._verify_completion(
            {
                "filterText": "import { readConfigFile$1 } from 'typescript';",
                "label": "readConfigFile",
            },
            trigger="import { readConfigFile$1 } from 'typescript';",
            details='readConfigFile'
        )

    def test_filter_text_4(self) -> None:
        # See the `test_filter_text_is_not_a_prefix_of_label` test above and
        # also https://github.com/sublimelsp/LSP/issues/771
        # This is probably a silly server behavior that we probably shouldn't need to support?
        self._verify_completion(
            {
                "label": "Implement all members",
                "filterText": "e",
            },
            trigger='e',
            details='Implement all members'
        )

    def test_filter_text_and_label_details_1(self) -> None:
        self._verify_completion(
            {
                "filterText": "banner",
                "label": "banner?",
                "labelDetails": {
                    "detail": "()"
                },
            },
            trigger='banner?()',
        )

    def test_filter_text_and_label_details_3(self) -> None:
        self._verify_completion(
            {
                "filterText": ".$attrs",
                "label": "$attrs",
                "labelDetails": {
                    "detail": "()"
                },
            },
            trigger='.$attrs',
            details='$attrs()'
        )

    def test_filter_text_and_label_details_4(self) -> None:
        self._verify_completion(
            {
                'label': 'create_texture',
                'labelDetails': {
                    'description': 'Texture2D',
                    'detail': ' (uint width, uint height, ubyte* ptr)'
                },
                'detail': 'Texture2D create_texture(uint width, uint height, ubyte* ptr)'
            },
            trigger='create_texture (uint width, uint height, ubyte* ptr)',
            annotation='Texture2D'
        )


class CompletionTriggerInfoUnitTests(TestCase):

    def test_label_only(self) -> None:
        self.assertEqual(completion_trigger_info('foo', '', ''), CompletionTriggerInfo('foo', '', False))

    def test_label_detail_type_annotation(self) -> None:
        self.assertEqual(
            completion_trigger_info('foo', 'int', ''), CompletionTriggerInfo('foo', 'int', True))

    def test_label_detail_function_signature(self) -> None:
        self.assertEqual(
            completion_trigger_info('foo', '(a, b)', ''), CompletionTriggerInfo('foo(a, b)', '', True))

    def test_label_detail_matching_filter_text_only_with_label_detail(self) -> None:
        # The filter text matches only when labelDetails.detail is appended to the label.
        self.assertEqual(
            completion_trigger_info('foo', 'bar', 'foob'), CompletionTriggerInfo('foobar', '', True))

    def test_filter_text_matching_label(self) -> None:
        self.assertEqual(
            completion_trigger_info('foo', '', 'fo'), CompletionTriggerInfo('foo', '', False))

    def test_filter_text_matching_label_but_not_label_detail(self) -> None:
        self.assertEqual(
            completion_trigger_info('foo', '(a)', 'foox'), CompletionTriggerInfo('foox', 'foo(a)', False))

    def test_filter_text_not_matching_label(self) -> None:
        self.assertEqual(
            completion_trigger_info('@foo', '', 'foo'), CompletionTriggerInfo('foo', '@foo', False))

    def test_filter_text_not_matching_label_with_label_detail(self) -> None:
        self.assertEqual(
            completion_trigger_info('@foo', '(a)', 'foo'), CompletionTriggerInfo('foo', '@foo(a)', False))

    def test_empty_label_with_filter_text(self) -> None:
        self.assertEqual(completion_trigger_info('', '', 'foo'), CompletionTriggerInfo('foo', '', False))
