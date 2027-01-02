import ast
import logging
from typing import List, Optional

from pylsp import hookimpl, uris
from rope.base import libutils
from rope.base.exceptions import ResourceNotFoundError
from pylsp.lsp import MessageType
from rope.refactor.rename import Rename

from pylsp_rope import refactoring, typing, commands
from pylsp_rope.text import normalize_newlines, rope_offset
from pylsp_rope.project import (
    get_project,
    get_resource,
    get_open_resources,
    is_virtual_document,
    rope_changeset_to_workspace_edit,
    new_project,
)


logger = logging.getLogger(__name__)


@hookimpl
def pylsp_settings():
    logger.info("Initializing pylsp_rope")

    return {
        "plugins": {
            # "autopep8_format": {"enabled": False},
            # "definition": {"enabled": False},
            # "flake8_lint": {"enabled": False},
            # "folding": {"enabled": False},
            # "highlight": {"enabled": False},
            # "hover": {"enabled": False},
            # "jedi_completion": {"enabled": False},
            # "jedi_rename": {"enabled": False},
            # "mccabe_lint": {"enabled": False},
            # "preload_imports": {"enabled": False},
            # "pycodestyle_lint": {"enabled": False},
            # "pydocstyle_lint": {"enabled": False},
            # "pyflakes_lint": {"enabled": False},
            # "pylint_lint": {"enabled": False},
            # "references": {"enabled": False},
            # "rope_completion": {"enabled": False},
            # "rope_rename": {"enabled": False},
            "pylsp_rope": {
                "enabled": True,
                "rename": False,
                "organize_imports": True,
            },
            # "signature": {"enabled": False},
            # "symbols": {"enabled": False},
            # "yapf_format": {"enabled": False},
        },
    }


@hookimpl
def pylsp_commands(config, workspace) -> List[str]:
    return [getattr(commands, cmd) for cmd in dir(commands) if not cmd.startswith("_")]


def _extraction_range(document, selection: typing.Range) -> typing.Range:
    """Expand a cursor to the largest single-line node starting there."""
    start = selection["start"]
    if start != selection["end"]:
        return selection

    try:
        tree = ast.parse(document.source)
    except (SyntaxError, ValueError):
        return selection
    line = start["line"]
    lines = document.lines
    if line >= len(lines) or start["character"] >= len(lines[line]):
        return selection
    # AST columns count UTF-8 bytes, not characters.
    text = lines[line]
    column = len(text[: start["character"]].encode("utf-8"))
    end_byte = column
    for node in ast.walk(tree):
        # Hoisting a loop condition can prevent it from being re-evaluated.
        if isinstance(node, ast.While) and (
            (node.test.lineno, node.test.col_offset)
            <= (line + 1, column)
            < (
                getattr(node.test, "end_lineno", 0),
                getattr(node.test, "end_col_offset", 0),
            )
        ):
            return selection
        if (
            isinstance(node, (ast.expr, ast.stmt))
            and node.lineno == line + 1 == getattr(node, "end_lineno", None)
            and node.col_offset == column
            # A name that is being assigned to or deleted is not an expression.
            and not isinstance(getattr(node, "ctx", None), (ast.Store, ast.Del))
        ):
            end_byte = max(end_byte, node.end_col_offset or column)
    if end_byte == column:
        return selection
    end = len(text.encode("utf-8")[:end_byte].decode("utf-8"))
    return {"start": start, "end": {"line": line, "character": end}}


@hookimpl
def pylsp_code_actions(
    config,
    workspace,
    document,
    range,
    context,
) -> List[typing.CodeAction]:
    logger.info("textDocument/codeAction: %s %s %s", document, range, context)
    if is_virtual_document(document.uri):
        return []

    extraction_range = _extraction_range(document, range)

    try:
        current = get_resource(workspace, document.uri)
    except ResourceNotFoundError:
        # rope cannot refactor a file that is not on disk. Return early, an
        # exception here would also discard the code actions of other plugins.
        return []

    class info:
        current_document, resource = current
        position = range["start"]
        start_offset = rope_offset(current_document, range["start"])
        end_offset = rope_offset(current_document, extraction_range["end"])
        selected_text = normalize_newlines(document.source)[start_offset:end_offset]

    project = get_project(workspace)
    for resource in get_open_resources(workspace):
        project.pycore._invalidate_resource_cache(resource)

    commands = {}
    commands.update(
        refactoring.CommandRefactorExtractMethod.get_code_actions(
            workspace,
            document=document,
            range=extraction_range,
        ),
    )
    commands.update(
        refactoring.CommandRefactorExtractVariable.get_code_actions(
            workspace,
            document=document,
            range=extraction_range,
        ),
    )
    commands.update(
        {
            "Inline method/variable/parameter": refactoring.CommandRefactorInline(
                workspace,
                document_uri=document.uri,
                position=info.position,
            ),
            "Use function": refactoring.CommandRefactorUseFunction(
                workspace,
                document_uri=document.uri,
                position=info.position,
            ),
            "Use function for current file only": refactoring.CommandRefactorUseFunction(
                workspace,
                document_uri=document.uri,
                position=info.position,
                documents=[document.uri],
            ),
            "To method object": refactoring.CommandRefactorMethodToMethodObject(
                workspace,
                document_uri=document.uri,
                position=info.position,
            ),
            "Convert local variable to field": refactoring.CommandRefactorLocalToField(
                workspace,
                document_uri=document.uri,
                position=info.position,
            ),
            "Organize import": refactoring.CommandSourceOrganizeImport(
                workspace,
                document_uri=document.uri,
            ),
            "Introduce parameter": refactoring.CommandIntroduceParameter(
                workspace,
                document_uri=document.uri,
                position=info.position,
            ),
        }
    )
    commands.update(
        refactoring.CommandRefactorMove.get_code_actions(
            workspace,
            document=document,
            position=info.position,
        ),
    )
    commands.update(
        refactoring.GenerateCode.get_code_actions(
            workspace,
            document=document,
            position=info.position,
        ),
    )

    cfg = config.plugin_settings("pylsp_rope", document_path=document.path)
    if not cfg.get("organize_imports", True):
        del commands["Organize import"]

    return [
        cmd.get_code_action(title=title)
        for title, cmd in commands.items()
        if cmd.is_valid(info)
    ]


@hookimpl
def pylsp_execute_command(config, workspace, command, arguments):
    logger.info("workspace/executeCommand: %s %s", command, arguments)

    commands = {cmd.name: cmd for cmd in refactoring.Command.__subclasses__()}

    try:
        return commands[command](workspace, **arguments[0])(
            # FIXME: Hardcode executeCommand to use WorkspaceEditWithChanges
            #        We need to upgrade this at some point.
            workspace_edit_format=["changes"],
        )
    except Exception as exc:
        logger.exception(
            "Exception when doing workspace/executeCommand: %s",
            str(exc),
            exc_info=exc,
        )
        workspace.show_message(
            f"pylsp-rope: {exc}",
            msg_type=MessageType.Error,
        )


@hookimpl
def pylsp_rename(
    config,
    workspace,
    document,
    position,
    new_name,
) -> Optional[typing.WorkspaceEdit]:
    cfg = config.plugin_settings("pylsp_rope", document_path=document.uri)
    if not cfg.get("rename", False):
        return None

    if is_virtual_document(document.uri):
        return None

    try:
        logger.info("textDocument/rename: %s %s %s", document, position, new_name)
        project = new_project(workspace)  # FIXME: we shouldn't have to always keep creating new projects here
        document, resource = get_resource(workspace, document.uri, project=project)

        rename = Rename(
            project=project,
            resource=resource,
            offset=rope_offset(document, position),
        )

        logger.debug(
            "Executing rename of %s to %s",
            document.word_at_position(position),
            new_name,
        )

        rope_changeset = rename.get_changes(new_name, in_hierarchy=True, docs=True)

        logger.debug("Finished rename: %s", rope_changeset.changes)
        workspace_edit = rope_changeset_to_workspace_edit(
            workspace,
            rope_changeset,
        )
        return workspace_edit
    except Exception as exc:
        logger.exception(
            "Exception when doing workspace/executeCommand: %s",
            str(exc),
            exc_info=exc,
        )
        workspace.show_message(
            f"pylsp-rope: {exc}",
            msg_type=MessageType.Error,
        )
    return None
