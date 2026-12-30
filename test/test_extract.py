from pathlib import Path
from types import SimpleNamespace

import pytest

from pylsp_rope import commands, plugin, typing
from pylsp_rope.text import Range
from test.conftest import create_document
from test.helpers import (
    assert_code_actions_do_not_offer,
    assert_single_document_edit,
    assert_text_edits,
)


@pytest.mark.parametrize(
    "source, expected",
    [
        ("x = a - |b - c", "b"),
        ("x = a |+ b", ""),
        ('x = "Q".|lower()', ""),
        ("x = a + b  # |note", ""),
        ("x = |a + b  # note", "a + b"),
        ("|\n", ""),
        ("|", ""),
        ("π = |α + β; y = 1", "α + β"),
        ("if |a + b:\n    pass", "a + b"),
        ("max(|a, b)", "a"),
        ("x = |(", ""),
        ("while |n:\n    n -= 1", ""),
        ("|print(x)  # note", "print(x)"),
        ("for |x in y:\n    pass", ""),
        ("a, |b = 1, 2", ""),
        ("with a as |b:\n    pass", ""),
        ("del |x", ""),
        ("|x = a + b", "x = a + b"),
    ],
)
def test_cursor_extraction_range(source, expected):
    column = source.index("|")
    text = source.replace("|", "")
    document = SimpleNamespace(source=text, lines=text.splitlines(True))
    cursor = Range((0, column))
    assert plugin._extraction_range(document, cursor) == Range(
        (0, column), (0, column + len(expected))
    )


def test_extract_inside_expression(config, workspace, document, code_action_context):
    path = Path(workspace.root_path) / "simple.py"
    path.write_text("a, b, c = 1, 2, 3\nx = a - b - c  # note\n")
    cursor = Range((1, 8))
    actions = plugin.pylsp_code_actions(
        config, workspace, document, cursor, code_action_context
    )
    command = next(a["command"] for a in actions if a["title"] == "Extract variable")
    assert command is not None
    plugin.pylsp_execute_command(
        config, workspace, command["command"], command["arguments"]
    )
    edits = assert_single_document_edit(workspace._endpoint.request.call_args, document)
    assert edits == [
        {
            "range": Range(1),
            "newText": "extracted_variable = b\nx = a - extracted_variable - c  # note\n",
        }
    ]


def test_extract_at_cursor(config, workspace, document, code_action_context):
    line = 7  # c = a + b
    column = document.lines[line].index("a + b")
    cursor = Range((line, column))
    actions = plugin.pylsp_code_actions(
        config, workspace, document, cursor, code_action_context
    )

    assert cursor == Range((line, column))
    commands_by_title = {
        action["title"]: action["command"]
        for action in actions
        if action["command"] is not None
    }
    expected = Range((line, column), (line, column + len("a + b")))
    for title in ("Extract method", "Extract variable"):
        arguments = commands_by_title[title]["arguments"]
        assert arguments is not None
        assert arguments[0]["range"] == expected

    command = commands_by_title["Extract variable"]
    plugin.pylsp_execute_command(
        config, workspace, command["command"], command["arguments"]
    )
    edits = assert_single_document_edit(workspace._endpoint.request.call_args, document)
    assert edits == [
        {
            "range": Range(line),
            "newText": "    extracted_variable = a + b\n    c = extracted_variable\n",
        }
    ]


def test_no_extraction_at_end_of_line(config, workspace, document, code_action_context):
    line = 7
    cursor = Range((line, len(document.lines[line].rstrip("\r\n"))))
    actions = plugin.pylsp_code_actions(
        config, workspace, document, cursor, code_action_context
    )

    assert_code_actions_do_not_offer(actions, commands.COMMAND_REFACTOR_EXTRACT_METHOD)
    assert_code_actions_do_not_offer(
        actions, commands.COMMAND_REFACTOR_EXTRACT_VARIABLE
    )


def test_extract_variable(config, workspace, code_action_context):
    document = create_document(workspace, "simple.py")
    line = 6
    start_col = document.lines[line].index("a + b")
    end_col = document.lines[line].index(")\n")
    selection = Range((line, start_col), (line, end_col))

    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=selection,
        context=code_action_context,
    )

    expected: typing.CodeAction = {
        "title": "Extract variable",
        "kind": "refactor.extract",
        "command": {
            "title": "Extract variable",
            "command": commands.COMMAND_REFACTOR_EXTRACT_VARIABLE,
            "arguments": [
                {
                    "document_uri": document.uri,
                    "range": selection,
                    "global_": False,
                    "similar": False,
                }
            ],
        },
    }

    assert expected in response

    assert expected["command"] is not None
    command = expected["command"]["command"]
    arguments = expected["command"]["arguments"]

    response = plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=command,
        arguments=arguments,
    )

    edit_request = workspace._endpoint.request.call_args

    document_edits = assert_single_document_edit(edit_request, document)
    new_text = assert_text_edits(document_edits, target="simple_extract_variable.py")
    assert "extracted_variable = " in new_text
    assert new_text.count("a + b") == 3


def test_extract_variable_with_similar(config, workspace, code_action_context):
    document = create_document(workspace, "simple.py")
    line = 6
    start_col = document.lines[line].index("a + b")
    end_col = document.lines[line].index(")\n")
    selection = Range((line, start_col), (line, end_col))

    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=selection,
        context=code_action_context,
    )

    expected: typing.CodeAction = {
        "title": "Extract variable including similar statements",
        "kind": "refactor.extract",
        "command": {
            "title": "Extract variable including similar statements",
            "command": commands.COMMAND_REFACTOR_EXTRACT_VARIABLE,
            "arguments": [
                {
                    "document_uri": document.uri,
                    "range": selection,
                    "global_": False,
                    "similar": True,
                }
            ],
        },
    }

    assert expected in response

    assert expected["command"] is not None
    command = expected["command"]["command"]
    arguments = expected["command"]["arguments"]

    response = plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=command,
        arguments=arguments,
    )

    edit_request = workspace._endpoint.request.call_args

    document_edits = assert_single_document_edit(edit_request, document)
    new_text = assert_text_edits(
        document_edits, target="simple_extract_variable_with_similar.py"
    )
    assert "extracted_variable = " in new_text
    assert new_text.count("a + b") == 2


def test_extract_global_variable(config, workspace, code_action_context):
    document = create_document(workspace, "method.py")
    line = 6
    start_col = document.lines[line].index("sys.stdin.read()")
    end_col = document.lines[line].index(")\n")
    selection = Range((line, start_col), (line, end_col))

    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=selection,
        context=code_action_context,
    )

    expected: typing.CodeAction = {
        "title": "Extract global variable",
        "kind": "refactor.extract",
        "command": {
            "title": "Extract global variable",
            "command": commands.COMMAND_REFACTOR_EXTRACT_VARIABLE,
            "arguments": [
                {
                    "document_uri": document.uri,
                    "range": selection,
                    "global_": True,
                    "similar": False,
                }
            ],
        },
    }

    assert expected in response

    assert expected["command"] is not None
    command = expected["command"]["command"]
    arguments = expected["command"]["arguments"]

    response = plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=command,
        arguments=arguments,
    )

    edit_request = workspace._endpoint.request.call_args

    document_edits = assert_single_document_edit(edit_request, document)
    new_text = assert_text_edits(
        document_edits, target="method_with_global_variable.py"
    )
    assert "extracted_variable = " in new_text
    assert new_text.count("extracted_variable = sys.stdin.read()") == 1
    assert new_text.count("sys.stdin.read()") == 2


def test_extract_global_variable_with_similar(config, workspace, code_action_context):
    document = create_document(workspace, "method.py")
    line = 6
    start_col = document.lines[line].index("sys.stdin.read()")
    end_col = document.lines[line].index(")\n")
    selection = Range((line, start_col), (line, end_col))

    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=selection,
        context=code_action_context,
    )

    expected: typing.CodeAction = {
        "title": "Extract global variable including similar statements",
        "kind": "refactor.extract",
        "command": {
            "title": "Extract global variable including similar statements",
            "command": commands.COMMAND_REFACTOR_EXTRACT_VARIABLE,
            "arguments": [
                {
                    "document_uri": document.uri,
                    "range": selection,
                    "global_": True,
                    "similar": True,
                }
            ],
        },
    }

    assert expected in response

    assert expected["command"] is not None
    command = expected["command"]["command"]
    arguments = expected["command"]["arguments"]

    response = plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=command,
        arguments=arguments,
    )

    edit_request = workspace._endpoint.request.call_args

    document_edits = assert_single_document_edit(edit_request, document)
    new_text = assert_text_edits(
        document_edits, target="method_with_similar_global_variable.py"
    )
    assert "extracted_variable = " in new_text
    assert new_text.count("extracted_variable = sys.stdin.read()") == 1
    assert new_text.count("sys.stdin.read()") == 1


def test_extract_variable_not_offered_when_selecting_non_expression(
    config, workspace, document, code_action_context
):
    line = 6
    start_col = document.lines[line].index("print")
    end_col = document.lines[line].index("+")
    selection = Range((line, start_col), (line, end_col))

    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=selection,
        context=code_action_context,
    )

    assert_code_actions_do_not_offer(
        response,
        command=commands.COMMAND_REFACTOR_EXTRACT_VARIABLE,
    )


def test_extract_method(config, workspace, code_action_context):
    document = create_document(workspace, "simple.py")
    selection = Range(6)

    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=selection,
        context=code_action_context,
    )

    expected: typing.CodeAction = {
        "title": "Extract method",
        "kind": "refactor.extract",
        "command": {
            "title": "Extract method",
            "command": commands.COMMAND_REFACTOR_EXTRACT_METHOD,
            "arguments": [
                {
                    "document_uri": document.uri,
                    "range": selection,
                    "global_": False,
                    "similar": False,
                }
            ],
        },
    }

    assert expected in response

    assert expected["command"] is not None
    command = expected["command"]["command"]
    arguments = expected["command"]["arguments"]

    response = plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=command,
        arguments=arguments,
    )

    edit_request = workspace._endpoint.request.call_args

    document_edits = assert_single_document_edit(edit_request, document)
    new_text = assert_text_edits(document_edits, target="simple_extract_method.py")
    assert "def extracted_method(" in new_text
    assert new_text.count("print(a + b)") == 2
    assert new_text.count("extracted_method(a, b)\n") == 1


def test_extract_method_with_similar(config, workspace, code_action_context):
    document = create_document(workspace, "simple.py")
    selection = Range(6)

    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=selection,
        context=code_action_context,
    )

    expected: typing.CodeAction = {
        "title": "Extract method including similar statements",
        "kind": "refactor.extract",
        "command": {
            "title": "Extract method including similar statements",
            "command": commands.COMMAND_REFACTOR_EXTRACT_METHOD,
            "arguments": [
                {
                    "document_uri": document.uri,
                    "range": selection,
                    "global_": False,
                    "similar": True,
                }
            ],
        },
    }

    assert expected in response

    assert expected["command"] is not None
    command = expected["command"]["command"]
    arguments = expected["command"]["arguments"]

    response = plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=command,
        arguments=arguments,
    )

    edit_request = workspace._endpoint.request.call_args

    document_edits = assert_single_document_edit(edit_request, document)
    new_text = assert_text_edits(
        document_edits, target="simple_extract_method_with_similar.py"
    )
    assert "def extracted_method(" in new_text
    assert new_text.count("print(a + b)") == 1
    assert new_text.count("extracted_method(a, b)\n") == 2


def test_extract_global_method(config, workspace, code_action_context):
    document = create_document(workspace, "method.py")
    line = 6
    start_col = document.lines[line].index("sys.stdin.read()")
    end_col = document.lines[line].index(")\n")
    selection = Range((line, start_col), (line, end_col))

    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=selection,
        context=code_action_context,
    )

    expected: typing.CodeAction = {
        "title": "Extract global method",
        "kind": "refactor.extract",
        "command": {
            "title": "Extract global method",
            "command": commands.COMMAND_REFACTOR_EXTRACT_METHOD,
            "arguments": [
                {
                    "document_uri": document.uri,
                    "range": selection,
                    "global_": True,
                    "similar": False,
                }
            ],
        },
    }

    assert expected in response

    assert expected["command"] is not None
    command = expected["command"]["command"]
    arguments = expected["command"]["arguments"]

    response = plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=command,
        arguments=arguments,
    )

    edit_request = workspace._endpoint.request.call_args

    document_edits = assert_single_document_edit(edit_request, document)
    new_text = assert_text_edits(
        document_edits, target="method_with_global_function.py"
    )
    assert "def extracted_method(" in new_text
    assert new_text.count("return sys.stdin.read()") == 1
    assert new_text.count("sys.stdin.read()") == 2
    assert new_text.count("extracted_method()") == 2


def test_extract_method_global_with_similar(config, workspace, code_action_context):
    document = create_document(workspace, "method.py")
    line = 6
    start_col = document.lines[line].index("sys.stdin.read()")
    end_col = document.lines[line].index(")\n")
    selection = Range((line, start_col), (line, end_col))

    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=selection,
        context=code_action_context,
    )

    expected: typing.CodeAction = {
        "title": "Extract global method including similar statements",
        "kind": "refactor.extract",
        "command": {
            "title": "Extract global method including similar statements",
            "command": commands.COMMAND_REFACTOR_EXTRACT_METHOD,
            "arguments": [
                {
                    "document_uri": document.uri,
                    "range": selection,
                    "global_": True,
                    "similar": True,
                }
            ],
        },
    }

    assert expected in response

    assert expected["command"] is not None
    command = expected["command"]["command"]
    arguments = expected["command"]["arguments"]

    response = plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=command,
        arguments=arguments,
    )

    edit_request = workspace._endpoint.request.call_args

    document_edits = assert_single_document_edit(edit_request, document)
    new_text = assert_text_edits(
        document_edits, target="method_with_similar_global_function.py"
    )
    assert "def extracted_method(" in new_text
    assert new_text.count("return sys.stdin.read()") == 1
    assert new_text.count("sys.stdin.read()") == 1
    assert new_text.count("extracted_method()") == 3
