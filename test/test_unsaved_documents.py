"""Code actions while an open document has no file on disk."""

from pathlib import Path

import pytest
from pylsp import uris

from pylsp_rope import plugin
from pylsp_rope.project import get_project, get_resource

SOURCE = "def f(a, b):\n    total = a + b\n    return total\n"
SELECTION = {
    "start": {"line": 1, "character": 12},
    "end": {"line": 1, "character": 17},
}


def open_document(workspace, path: Path, source: str = SOURCE):
    uri = uris.from_fs_path(str(path))
    workspace.put_document(uri, source)
    return workspace.get_document(uri)


def saved_document(workspace, name: str = "saved.py"):
    path = Path(workspace.root_path) / name
    path.write_text(SOURCE)
    return open_document(workspace, path)


def code_actions(config, workspace, document, context):
    return plugin.pylsp_code_actions(
        config, workspace, document=document, range=SELECTION, context=context
    )


def open_unsaved(workspace, tmp_path_factory):
    open_document(workspace, Path(workspace.root_path) / "new.py")


def open_unsaved_in_missing_folder(workspace, tmp_path_factory):
    open_document(workspace, Path(workspace.root_path) / "missing" / "new.py")


def open_unsaved_outside_workspace(workspace, tmp_path_factory):
    open_document(workspace, tmp_path_factory.mktemp("outside") / "new.py")


def open_then_delete(workspace, tmp_path_factory):
    Path(saved_document(workspace, "gone.py").path).unlink()


def open_untitled(workspace, tmp_path_factory):
    workspace.put_document("untitled:Untitled-1", SOURCE)


def open_in_memory(workspace, tmp_path_factory):
    workspace.put_document("inmemory://model/1", SOURCE)


def open_notebook(workspace, tmp_path_factory):
    notebook = uris.from_fs_path(str(Path(workspace.root_path) / "new.ipynb"))
    cell = "vscode-notebook-cell:/new.ipynb#cell"
    workspace.put_notebook_document(
        notebook, "jupyter-notebook", [{"kind": 2, "document": cell}]
    )
    workspace.put_cell_document(cell, notebook, "python", SOURCE)


@pytest.mark.parametrize(
    "open_other",
    [
        open_unsaved,
        open_unsaved_in_missing_folder,
        open_unsaved_outside_workspace,
        open_then_delete,
        open_untitled,
        open_in_memory,
        open_notebook,
    ],
)
def test_document_without_a_file_does_not_affect_others(
    config, workspace, code_action_context, tmp_path_factory, open_other
):
    document = saved_document(workspace)
    expected = code_actions(config, workspace, document, code_action_context)
    assert expected

    open_other(workspace, tmp_path_factory)

    assert code_actions(config, workspace, document, code_action_context) == expected


def test_unsaved_document_has_no_actions_until_saved(
    config, workspace, code_action_context
):
    path = Path(workspace.root_path) / "new.py"
    document = open_document(workspace, path)

    assert code_actions(config, workspace, document, code_action_context) == []

    path.write_text(SOURCE)

    assert code_actions(config, workspace, document, code_action_context)


def test_deleted_document_has_no_actions(config, workspace, code_action_context):
    document = saved_document(workspace)
    Path(document.path).unlink()

    assert code_actions(config, workspace, document, code_action_context) == []


@pytest.mark.parametrize("delete", [False, True])
def test_cached_module_of_open_document_is_dropped(
    config, workspace, code_action_context, delete
):
    document = saved_document(workspace)
    other = saved_document(workspace, "other.py")
    project = get_project(workspace)
    resource = get_resource(workspace, other.uri)[1]
    stale = project.get_pymodule(resource)
    assert project.pycore.module_cache.module_map[resource] is stale

    if delete:
        Path(other.path).unlink()
    code_actions(config, workspace, document, code_action_context)

    assert project.pycore.module_cache.module_map.get(resource) is not stale
