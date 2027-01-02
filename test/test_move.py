import subprocess
import sys
from pathlib import Path

import pytest
from pylsp import uris

from pylsp_rope import commands, plugin
from pylsp_rope.text import Range


def open_module(workspace, name, source):
    path = Path(workspace.root_path) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(source.encode())
    uri = uris.from_fs_path(str(path))
    workspace.put_document(uri, source)
    return workspace.get_document(uri)


def position_of(document, word):
    offset = document.source.index(word)
    head = document.source[:offset]
    return {"line": head.count("\n"), "character": offset - head.rfind("\n") - 1}


def move_actions(config, workspace, document, word, context):
    position = position_of(document, word)
    at = (position["line"], position["character"])
    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=Range(at, at),
        context=context,
    )
    return [action for action in response if action["kind"] == "refactor.move"]


def move(config, workspace, document, word, destination_uri):
    plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=commands.COMMAND_REFACTOR_MOVE,
        arguments=[
            {
                "document_uri": document.uri,
                "position": position_of(document, word),
                "destination_uri": destination_uri,
            }
        ],
    )


def apply_edits(workspace):
    """The new text of each document in the only applyEdit request"""
    workspace._endpoint.request.assert_called_once()
    changes = workspace._endpoint.request.call_args[0][1]["edit"]["changes"]
    result = {}
    for uri, edits in changes.items():
        document = workspace.get_document(uri)
        source = document.source
        for edit in reversed(edits):
            start = document.offset_at_position(edit["range"]["start"])
            end = document.offset_at_position(edit["range"]["end"])
            source = source[:start] + edit["newText"] + source[end:]
        path = Path(uris.to_fs_path(uri))
        result[path.relative_to(workspace.root_path).as_posix()] = source
    return result


def run_main(workspace):
    return subprocess.run(
        [sys.executable, "-B", "main.py"],
        cwd=workspace.root_path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


HELPER = "def helper():\n    return 'helper'\n"
MAIN = "from source import helper\nprint(helper())\n"


def test_move_function_and_update_imports(config, workspace, code_action_context):
    source = open_module(workspace, "source.py", HELPER)
    open_module(workspace, "target.py", "")
    open_module(workspace, "main.py", MAIN)

    actions = move_actions(config, workspace, source, "helper", code_action_context)

    assert [action["title"] for action in actions] == [
        "Move to target.py",
        "Move to main.py",
    ]
    plugin.pylsp_execute_command(
        config,
        workspace,
        commands.COMMAND_REFACTOR_MOVE,
        actions[0]["command"]["arguments"],
    )
    new = apply_edits(workspace)
    assert "def helper" not in new["source.py"]
    assert "def helper" in new["target.py"]
    assert "import target" in new["main.py"]


@pytest.mark.parametrize(
    "files, cursor_in, word",
    [
        ({"source.py": HELPER, "main.py": MAIN}, "source.py", "helper"),
        ({"source.py": HELPER, "main.py": MAIN}, "main.py", "helper())"),
        (
            {
                "source.py": "LIMIT = 5\n",
                "main.py": "import source\nprint(source.LIMIT)\n",
            },
            "source.py",
            "LIMIT",
        ),
        (
            {
                "source.py": "LIMIT = 5\n\ndef helper():\n    return LIMIT\n",
                "main.py": MAIN,
            },
            "source.py",
            "helper",
        ),
    ],
    ids=["definition", "use", "variable", "uses a name left behind"],
)
def test_moved_program_behaves_the_same(config, workspace, files, cursor_in, word):
    documents = {
        name: open_module(workspace, name, source) for name, source in files.items()
    }
    target = open_module(workspace, "target.py", "")
    before = run_main(workspace)

    move(config, workspace, documents[cursor_in], word, target.uri)
    for name, source in apply_edits(workspace).items():
        Path(workspace.root_path, name).write_text(source)

    assert run_main(workspace) == before
    assert Path(workspace.root_path, "target.py").read_text() != ""


@pytest.mark.parametrize(
    "source, word",
    [
        ("class A:\n    def method(self):\n        pass\n", "method"),
        ("def outer():\n    def inner():\n        pass\n", "inner"),
        ("import other\n", "other"),
        ("print(1)\n", "print"),
    ],
    ids=["method", "local function", "module", "builtin"],
)
def test_move_not_offered_for_other_names(
    config, workspace, code_action_context, source, word
):
    open_module(workspace, "other.py", "")
    document = open_module(workspace, "source.py", source)

    assert move_actions(config, workspace, document, word, code_action_context) == []


def test_move_not_offered_with_no_other_module_open(
    config, workspace, code_action_context
):
    source = open_module(workspace, "source.py", HELPER)

    assert move_actions(config, workspace, source, "helper", code_action_context) == []


def test_only_modules_of_the_project_are_offered(
    config, workspace, code_action_context, tmp_path_factory
):
    source = open_module(workspace, "source.py", HELPER)
    open_module(workspace, "pkg/target.py", "")
    open_module(workspace, "notes.txt", "")
    open_module(workspace, ".ropeproject/hidden.py", "")
    outside = tmp_path_factory.mktemp("outside") / "outside.py"
    outside.write_text("")
    workspace.put_document(uris.from_fs_path(str(outside)), "")
    unsaved = Path(workspace.root_path, "unsaved.py")
    workspace.put_document(uris.from_fs_path(str(unsaved)), "")
    old_version = open_module(workspace, "old.py", "")
    workspace.rm_document(old_version.uri)
    workspace.put_document(old_version.uri.replace("file:", "git:", 1), "")
    workspace.put_notebook_document(
        uris.from_fs_path(str(Path(workspace.root_path, "book.ipynb"))),
        "jupyter-notebook",
        [],
    )

    actions = move_actions(config, workspace, source, "helper", code_action_context)

    assert [action["title"] for action in actions] == ["Move to pkg/target.py"]


def test_move_is_offered_to_a_module_created_later(
    config, workspace, code_action_context
):
    source = open_module(workspace, "source.py", HELPER)
    move_actions(config, workspace, source, "helper", code_action_context)
    open_module(workspace, "late.py", "")

    actions = move_actions(config, workspace, source, "helper", code_action_context)

    assert [action["title"] for action in actions] == ["Move to late.py"]


def test_move_uses_unsaved_contents(config, workspace):
    source = open_module(workspace, "source.py", HELPER)
    target = open_module(workspace, "target.py", "")
    workspace.put_document(source.uri, HELPER.replace("'helper'", "'unsaved'"))

    move(config, workspace, workspace.get_document(source.uri), "helper", target.uri)

    assert "'unsaved'" in apply_edits(workspace)["target.py"]


def test_move_in_a_document_with_windows_newlines(config, workspace):
    source = open_module(
        workspace, "source.py", "x = 1\r\n\r\n\r\ndef helper():\r\n    return x\r\n"
    )
    target = open_module(workspace, "target.py", "")

    move(config, workspace, source, "helper", target.uri)

    assert "def helper" not in apply_edits(workspace)["source.py"]


@pytest.mark.parametrize(
    "source, word, destination, message",
    [
        (HELPER, "helper", "source.py", "same module"),
        (HELPER, "helper", "missing.py", "does not exist"),
        ("class A:\n    def method(self): pass\n", "method", "target.py", "global"),
        ("def helper(:\n", "helper", "target.py", "Syntax error"),
    ],
    ids=["same module", "missing destination", "method", "syntax error"],
)
def test_refusal_is_shown_and_nothing_is_edited(
    config, workspace, source, word, destination, message
):
    document = open_module(workspace, "source.py", source)
    open_module(workspace, "target.py", "")
    destination_uri = uris.from_fs_path(str(Path(workspace.root_path, destination)))

    move(config, workspace, document, word, destination_uri)

    workspace._endpoint.request.assert_not_called()
    workspace._endpoint.notify.assert_called_once()
    shown = str(workspace._endpoint.notify.call_args)
    assert "pylsp-rope: " in shown and message in shown


@pytest.mark.parametrize("destination", ["notes.txt", ".ropeproject/hidden.py"])
def test_command_refuses_a_destination_that_would_lose_the_definition(
    config, workspace, destination
):
    source = open_module(workspace, "source.py", HELPER)
    target = open_module(workspace, destination, "")

    move(config, workspace, source, "helper", target.uri)

    workspace._endpoint.request.assert_not_called()
    assert "is not a module" in str(workspace._endpoint.notify.call_args)


@pytest.mark.parametrize(
    "source_name, source, word",
    [
        ("source.py", "from json import dumps\ndumps(1)\n", "dumps(1)"),
        (".ropeproject/hidden.py", HELPER, "helper"),
    ],
    ids=["library", "ignored folder"],
)
def test_code_outside_the_project_is_not_moved(
    config, workspace, code_action_context, source_name, source, word
):
    document = open_module(workspace, source_name, source)
    target = open_module(workspace, "target.py", "")

    assert move_actions(config, workspace, document, word, code_action_context) == []
    move(config, workspace, document, word, target.uri)

    workspace._endpoint.request.assert_not_called()
    assert "is not a module" in str(workspace._endpoint.notify.call_args)


def test_move_updates_an_importer_created_after_an_earlier_request(
    config, workspace, code_action_context
):
    source = open_module(workspace, "source.py", HELPER)
    target = open_module(workspace, "target.py", "")
    move_actions(config, workspace, source, "helper", code_action_context)
    Path(workspace.root_path, "main.py").write_text(MAIN)

    move(config, workspace, source, "helper", target.uri)

    assert "main.py" in apply_edits(workspace)
