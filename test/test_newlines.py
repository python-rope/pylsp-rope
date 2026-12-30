"""Refactorings must act on the same text whatever the line endings are."""

from pathlib import Path

import pytest
from pylsp import uris

from pylsp_rope import plugin
from pylsp_rope.text import Position, Range, normalize_newlines, rope_offset
from test.helpers import assert_single_document_edit

# The blank lines shift a wrong offset for "beta" onto "alpha".
SOURCE = "alpha = 1\nbeta = 2\n\n\n\n\n\n\nx = beta + alpha\nprint(x)\n"
LINE = 8

newlines = pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])


def open_document(workspace, source, newline):
    source = source.replace("\n", newline)
    path = Path(workspace.root_path) / "newlines.py"
    path.write_bytes(source.encode("utf-8"))
    uri = uris.from_fs_path(str(path))
    workspace.put_document(uri, source)
    return workspace.get_document(uri)


def apply_edits(document, edits):
    """Return the edited document, ignoring the kind of line endings"""
    lines = document.lines
    for edit in sorted(
        edits, key=lambda edit: edit["range"]["start"]["line"], reverse=True
    ):
        start, end = edit["range"]["start"], edit["range"]["end"]
        assert start["character"] == end["character"] == 0
        lines[start["line"] : end["line"]] = [edit["newText"]]
    return normalize_newlines("".join(lines))


def run_code_action(config, workspace, document, selection, title):
    actions = plugin.pylsp_code_actions(config, workspace, document, selection, {})
    command = next(a["command"] for a in actions if a["title"] == title)
    plugin.pylsp_execute_command(
        config, workspace, command["command"], command["arguments"]
    )
    edits = assert_single_document_edit(workspace._endpoint.request.call_args, document)
    return apply_edits(document, edits)


@newlines
def test_rope_offset(workspace, newline):
    document = open_document(workspace, SOURCE, newline)
    assert rope_offset(document, Position(0, 3)) == 3
    assert rope_offset(document, Position(LINE, 4)) == SOURCE.index("beta +")
    assert rope_offset(document, Position(LINE + 2, 0)) == len(SOURCE)


def test_rope_offset_with_mixed_newlines(workspace):
    document = open_document(workspace, "a\r\nb\nc\rd", "\n")
    assert rope_offset(document, Position(3, 0)) == len("a\nb\nc\n")


@newlines
@pytest.mark.parametrize("end", [4, 16], ids=["cursor", "selection"])
def test_extract_variable(config, workspace, newline, end):
    document = open_document(workspace, SOURCE, newline)
    new_text = run_code_action(
        config, workspace, document, Range((LINE, 4), (LINE, end)), "Extract variable"
    )
    assert new_text == SOURCE.replace(
        "x = beta + alpha", "extracted_variable = beta + alpha\nx = extracted_variable"
    )
