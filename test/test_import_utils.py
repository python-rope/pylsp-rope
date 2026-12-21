from pathlib import Path

import pytest
from pylsp.config.config import Config

from pylsp_rope import commands, plugin, typing
from pylsp_rope.text import Range
from test.conftest import create_document
from test.helpers import (
    assert_text_edits,
    assert_single_document_edit,
)


def configure(config, **settings):
    config.update({"plugins": {"pylsp_rope": settings}})


def get_code_actions(config, workspace, document, code_action_context):
    return plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=Range((6, 10), (6, 15)),
        context=code_action_context,
    )


def without_organize_import(actions):
    return [
        action
        for action in actions
        if action["command"]["command"] != commands.COMMAND_SOURCE_ORGANIZE_IMPORT
    ]


@pytest.mark.parametrize("settings", [{}, {"organize_imports": True}])
def test_organize_import_offered(config, workspace, code_action_context, settings):
    document = create_document(workspace, "redundant_import.py")
    expected = get_code_actions(config, workspace, document, code_action_context)

    configure(config, **settings)
    actions = get_code_actions(config, workspace, document, code_action_context)

    assert actions == expected
    assert len(without_organize_import(actions)) == len(actions) - 1


def test_organize_import_disabled_and_enabled_again(
    config, workspace, code_action_context
):
    document = create_document(workspace, "redundant_import.py")
    expected = get_code_actions(config, workspace, document, code_action_context)

    configure(config, organize_imports=False)
    actions = get_code_actions(config, workspace, document, code_action_context)
    assert actions == without_organize_import(expected)
    assert len(actions) == len(expected) - 1

    configure(config, organize_imports=True)
    actions = get_code_actions(config, workspace, document, code_action_context)
    assert actions == expected


class PerDocumentSettings:
    """A config source which disables organize_imports for a single file"""

    def user_config(self):
        return {}

    def project_config(self, document_path):
        if Path(document_path).name != "redundant_import.py":
            return {}
        return {"plugins": {"pylsp_rope": {"organize_imports": False}}}


def test_organize_import_setting_is_resolved_per_document(
    workspace, code_action_context
):
    config = Config(workspace.root_uri, {}, 0, {})
    config._config_sources["per_document"] = PerDocumentSettings()
    config.update({"configurationSources": ["per_document"]})
    disabled = create_document(workspace, "redundant_import.py")
    enabled = create_document(workspace, "simple.py")

    for document, is_offered in [(disabled, False), (enabled, True), (disabled, False)]:
        actions = get_code_actions(config, workspace, document, code_action_context)
        assert (without_organize_import(actions) != actions) is is_offered


@pytest.mark.parametrize(
    "settings, expected",
    [
        ({}, True),
        ({"organize_imports": None}, True),
        ({"organize_imports": False}, False),
    ],
)
def test_organize_import_setting_from_client(workspace, settings, expected):
    client_settings = {"plugins": {"pylsp_rope": settings}}

    # as initializationOptions
    config = Config(workspace.root_uri, {"pylsp": client_settings}, 0, {})
    assert config.plugin_settings("pylsp_rope")["organize_imports"] is expected

    # as workspace/didChangeConfiguration
    config = Config(workspace.root_uri, {}, 0, {})
    config.update(client_settings)
    assert config.plugin_settings("pylsp_rope")["organize_imports"] is expected


def test_organize_import_command_works_when_code_action_disabled(config, workspace):
    configure(config, organize_imports=False)
    document = create_document(workspace, "redundant_import.py")

    plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=commands.COMMAND_SOURCE_ORGANIZE_IMPORT,
        arguments=[{"document_uri": document.uri}],
    )

    edit_request = workspace._endpoint.request.call_args
    document_edits = assert_single_document_edit(edit_request, document)
    new_text = assert_text_edits(document_edits, target="simple.py")
    assert new_text.count("import sys") == 1


def test_organize_import(config, workspace, document, code_action_context):
    document = create_document(workspace, "redundant_import.py")
    line = 1
    start_col = 0
    end_col = 0
    selection = Range((line, start_col), (line, end_col))

    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=selection,
        context=code_action_context,
    )

    expected: typing.CodeAction = {
        "title": "Organize import",
        "kind": "source.organizeImports",
        "command": {
            "title": "Organize import",
            "command": commands.COMMAND_SOURCE_ORGANIZE_IMPORT,
            "arguments": [
                {
                    "document_uri": document.uri,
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
    new_text = assert_text_edits(document_edits, target="simple.py")
    assert document.source.count("import sys") == 2
    assert new_text.count("import sys") == 1
