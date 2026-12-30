"""Documents that are not files, even if their URI has the path of one."""

from pathlib import Path

import pytest
from pylsp import uris

from pylsp_rope import plugin
from pylsp_rope.project import is_virtual_document
from pylsp_rope.text import Position, Range

SOURCE = "import os\nbeta = 1\nprint(beta + 2)\n"
# A refactoring that reads the file instead of the document would edit alpha
SAVED_SOURCE = "# saved\nalpha = 1\nprint(alpha)\n"


@pytest.fixture
def saved_uri(workspace):
    path = Path(workspace.root_path) / "saved.py"
    path.write_text(SAVED_SOURCE)
    return uris.from_fs_path(str(path))


def open_file(workspace, saved_uri):
    workspace.put_document(saved_uri, SOURCE)
    return workspace.get_document(saved_uri)


def open_untitled(workspace, saved_uri):
    uri = saved_uri.replace("file:", "untitled:", 1)
    workspace.put_document(uri, SOURCE)
    return workspace.get_document(uri)


def open_git_version(workspace, saved_uri):
    uri = saved_uri.replace("file:", "git:", 1) + "?HEAD"
    workspace.put_document(uri, SOURCE)
    return workspace.get_document(uri)


def open_notebook_cell(workspace, saved_uri):
    path = Path(workspace.root_path) / "saved.ipynb"
    path.write_text("{}")
    notebook = uris.from_fs_path(str(path))
    cell = notebook.replace("file:", "vscode-notebook-cell:", 1) + "#cell"
    workspace.put_notebook_document(
        notebook, "jupyter-notebook", [{"kind": 2, "document": cell}]
    )
    workspace.put_cell_document(cell, notebook, "python", SOURCE)
    return workspace.get_document(cell)


virtual_documents = pytest.mark.parametrize(
    "open_virtual", [open_untitled, open_git_version, open_notebook_cell]
)


def code_actions(config, workspace, document, context):
    selection = Range((2, 6), (2, 14))
    return plugin.pylsp_code_actions(config, workspace, document, selection, context)


def rename(config, workspace, document):
    config._plugin_settings["plugins"]["pylsp_rope"] = {"rename": True}
    return plugin.pylsp_rename(config, workspace, document, Position(1, 0), "renamed")


@virtual_documents
def test_virtual_document_has_no_code_actions(
    config, workspace, code_action_context, saved_uri, open_virtual
):
    document = open_virtual(workspace, saved_uri)
    assert code_actions(config, workspace, document, code_action_context) == []


@virtual_documents
def test_virtual_document_is_not_renamed(config, workspace, saved_uri, open_virtual):
    document = open_virtual(workspace, saved_uri)
    assert rename(config, workspace, document) is None
    workspace._endpoint.notify.assert_not_called()


def test_file_is_not_affected(config, workspace, code_action_context, saved_uri):
    document = open_file(workspace, saved_uri)
    assert code_actions(config, workspace, document, code_action_context)
    assert rename(config, workspace, document)["changes"].keys() == {saved_uri}


@pytest.mark.parametrize(
    "uri, expected",
    [
        ("file:///folder/module.py", False),
        ("file:///c%3A/folder/module.py", False),
        ("untitled:Untitled-1", True),
        ("git:/folder/module.py?HEAD", True),
        ("vscode-notebook-cell:/folder/notebook.ipynb#cell", True),
        ("cell_1_uri", True),
    ],
)
def test_is_virtual_document(uri, expected):
    assert is_virtual_document(uri) == expected
