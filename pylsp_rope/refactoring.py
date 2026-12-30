import ast
import os
from typing import List, Optional

from rope.contrib import generate
from rope.refactor import (
    extract,
    inline,
    method_object,
    usefunction,
    localtofield,
    importutils,
    introduce_parameter,
    move,
)

from pylsp_rope import typing, commands, move_checks
from pylsp_rope.project import (
    WorkspaceEditFormat,
    get_project,
    get_resource,
    get_resources,
    apply_rope_changeset,
    new_project,
    DEFAULT_WORKSPACE_EDIT_FORMAT,
)
from pylsp_rope.text import rope_offset
from pylsp_rope.typing import DocumentUri, CodeActionKind


class Command:
    name: str
    title: str
    kind: CodeActionKind

    def __init__(self, workspace, **arguments):
        self.workspace = workspace
        self.arguments = arguments
        self.__dict__.update(**arguments)

    def __call__(
        self,
        *,
        workspace_edit_format: List[
            WorkspaceEditFormat
        ] = DEFAULT_WORKSPACE_EDIT_FORMAT,
    ):
        rope_changeset = self.get_changes()
        if rope_changeset is not None:
            apply_rope_changeset(
                self.workspace,
                rope_changeset,
                workspace_edit_format,
            )

    def get_changes(self):
        """
        Calculate the rope changeset to perform this refactoring.
        """

    def validate(self, info) -> None:
        """
        Override this method to raise an exception if this refactoring command
        cannot be performed
        """

    def is_valid(self, info):
        try:
            self.validate(info)
        except Exception:
            return False
        else:
            return True
        return False

    def get_code_action(self, title: str) -> typing.CodeAction:
        return {
            "title": title,
            "kind": self.kind,
            "command": {
                "title": title,
                "command": self.name,
                "arguments": [self.arguments],
            },
        }

    @property  # FIXME: backport cached_property
    def project(self):
        if not hasattr(self, "_project"):
            self._project = get_project(self.workspace)
        return self._project


class CommandRefactorExtractMethod(Command):
    name = commands.COMMAND_REFACTOR_EXTRACT_METHOD
    kind: CodeActionKind = "refactor.extract"

    document_uri: DocumentUri
    range: typing.Range
    similar: bool
    global_: bool

    def validate(self, info):
        # FIXME: requires rope.refactor.extract._ExceptionalConditionChecker for proper checking
        if not info.selected_text.strip():
            raise ValueError("Extract method requires a non-empty selection")

    def get_changes(self):
        current_document, resource = get_resource(self.workspace, self.document_uri)

        refactoring = extract.ExtractMethod(
            project=self.project,
            resource=resource,
            start_offset=rope_offset(current_document, self.range["start"]),
            end_offset=rope_offset(current_document, self.range["end"]),
        )
        rope_changeset = refactoring.get_changes(
            extracted_name="extracted_method",
            similar=self.similar,
            global_=self.global_,
        )
        return rope_changeset

    @classmethod
    def get_code_actions(cls, workspace, document, range):
        return {
            "Extract method including similar statements": cls(
                workspace,
                document_uri=document.uri,
                range=range,
                global_=False,
                similar=True,
            ),
            "Extract method": cls(
                workspace,
                document_uri=document.uri,
                range=range,
                global_=False,
                similar=False,
            ),
            "Extract global method including similar statements": cls(
                workspace,
                document_uri=document.uri,
                range=range,
                global_=True,
                similar=True,
            ),
            "Extract global method": cls(
                workspace,
                document_uri=document.uri,
                range=range,
                global_=True,
                similar=False,
            ),
        }


class CommandRefactorExtractVariable(Command):
    name = commands.COMMAND_REFACTOR_EXTRACT_VARIABLE
    kind: CodeActionKind = "refactor.extract"

    document_uri: DocumentUri
    range: typing.Range
    similar: bool
    global_: bool

    def validate(self, info):
        # FIXME: requires rope.refactor.extract._ExceptionalConditionChecker for proper checking
        ast.parse(info.selected_text, mode="eval")

    def get_changes(self):
        current_document, resource = get_resource(self.workspace, self.document_uri)

        refactoring = extract.ExtractVariable(
            project=self.project,
            resource=resource,
            start_offset=rope_offset(current_document, self.range["start"]),
            end_offset=rope_offset(current_document, self.range["end"]),
        )
        rope_changeset = refactoring.get_changes(
            extracted_name="extracted_variable",
            similar=self.similar,
            global_=self.global_,
        )
        return rope_changeset

    @classmethod
    def get_code_actions(cls, workspace, document, range):
        return {
            "Extract variable including similar statements": cls(
                workspace,
                document_uri=document.uri,
                range=range,
                global_=False,
                similar=True,
            ),
            "Extract variable": cls(
                workspace,
                document_uri=document.uri,
                range=range,
                global_=False,
                similar=False,
            ),
            "Extract global variable including similar statements": cls(
                workspace,
                document_uri=document.uri,
                range=range,
                global_=True,
                similar=True,
            ),
            "Extract global variable": cls(
                workspace,
                document_uri=document.uri,
                range=range,
                global_=True,
                similar=False,
            ),
        }


class CommandRefactorInline(Command):
    name = commands.COMMAND_REFACTOR_INLINE
    kind: CodeActionKind = "refactor.inline"

    document_uri: DocumentUri
    position: typing.Position

    def validate(self, info):
        refactoring = inline.create_inline(
            project=self.project,
            resource=info.resource,
            offset=rope_offset(info.current_document, info.position),
        )
        rope_changeset = refactoring.get_changes()
        if not rope_changeset.changes:
            raise Exception("Not offering changeless inline refactor")

    def get_changes(self):
        current_document, resource = get_resource(self.workspace, self.document_uri)

        refactoring = inline.create_inline(
            project=self.project,
            resource=resource,
            offset=rope_offset(current_document, self.position),
        )
        rope_changeset = refactoring.get_changes()
        return rope_changeset


class CommandRefactorUseFunction(Command):
    name = commands.COMMAND_REFACTOR_USE_FUNCTION
    kind: CodeActionKind = "refactor"

    document_uri: DocumentUri
    documents: Optional[List[DocumentUri]] = None
    position: typing.Position

    def validate(self, info):
        usefunction.UseFunction(
            project=self.project,
            resource=info.resource,
            offset=rope_offset(info.current_document, info.position),
        )

    def get_changes(self):
        current_document, resource = get_resource(self.workspace, self.document_uri)

        refactoring = usefunction.UseFunction(
            project=self.project,
            resource=resource,
            offset=rope_offset(current_document, self.position),
        )
        resources = (
            get_resources(self.workspace, self.documents)
            if self.documents is not None
            else None
        )
        rope_changeset = refactoring.get_changes(
            resources=resources,
        )
        return rope_changeset


class CommandRefactorMethodToMethodObject(Command):
    name = commands.COMMAND_REFACTOR_METHOD_TO_METHOD_OBJECT
    kind: CodeActionKind = "refactor.rewrite"

    document_uri: DocumentUri
    position: typing.Position

    def validate(self, info):
        method_object.MethodObject(
            project=self.project,
            resource=info.resource,
            offset=rope_offset(info.current_document, self.position),
        )

    def get_changes(self):
        current_document, resource = get_resource(self.workspace, self.document_uri)

        refactoring = method_object.MethodObject(
            project=self.project,
            resource=resource,
            offset=rope_offset(current_document, self.position),
        )
        rope_changeset = refactoring.get_changes(classname="NewMethodObject")
        return rope_changeset


class CommandRefactorLocalToField(Command):
    name = commands.COMMAND_REFACTOR_LOCAL_TO_FIELD
    kind: CodeActionKind = "refactor.rewrite"

    document_uri: DocumentUri
    position: typing.Position

    def validate(self, info):
        localtofield.LocalToField(
            project=self.project,
            resource=info.resource,
            offset=rope_offset(info.current_document, self.position),
        )

    def get_changes(self):
        current_document, resource = get_resource(self.workspace, self.document_uri)

        refactoring = localtofield.LocalToField(
            project=self.project,
            resource=resource,
            offset=rope_offset(current_document, self.position),
        )
        rope_changeset = refactoring.get_changes()
        return rope_changeset


class CommandSourceOrganizeImport(Command):
    name = commands.COMMAND_SOURCE_ORGANIZE_IMPORT
    kind: CodeActionKind = "source.organizeImports"

    document_uri: DocumentUri

    def get_changes(self):
        current_document, resource = get_resource(self.workspace, self.document_uri)

        organizer = importutils.ImportOrganizer(
            project=self.project,
        )
        rope_changeset = organizer.organize_imports(
            resource=resource,
        )
        return rope_changeset


class CommandIntroduceParameter(Command):
    name = commands.COMMAND_INTRODUCE_PARAMETER
    kind: CodeActionKind = "refactor"

    document_uri: DocumentUri
    position: typing.Position

    def validate(self, info):
        introduce_parameter.IntroduceParameter(
            project=self.project,
            resource=info.resource,
            offset=rope_offset(info.current_document, self.position),
        )

    def get_changes(self):
        current_document, resource = get_resource(self.workspace, self.document_uri)

        refactoring = introduce_parameter.IntroduceParameter(
            project=self.project,
            resource=resource,
            offset=rope_offset(current_document, self.position),
        )
        rope_changeset = refactoring.get_changes(
            new_parameter="new_parameter",
        )
        return rope_changeset


class CommandRefactorMove(Command):
    """
    Move the global function or class under the cursor to another module, and
    update the imports that refer to it
    """

    name = commands.COMMAND_REFACTOR_MOVE
    kind: CodeActionKind = "refactor.move"

    document_uri: DocumentUri
    position: typing.Position
    destination_uri: DocumentUri

    def validate(self, info):
        self._create_move(info.current_document)

    @property
    def project(self):
        # Not the cached project: it doesn't see files created since it was
        # first used, such as a new module to move into
        if not hasattr(self, "_project"):
            self._project = new_project(self.workspace)
        return self._project

    def get_changes(self):
        current_document = self.workspace.get_document(self.document_uri)
        refactoring, destination = self._create_move(current_document)
        changeset = refactoring.get_changes(destination)
        move_checks.check_changes(
            self.project,
            refactoring.source,
            destination,
            refactoring.old_name,
            changeset,
        )
        return changeset

    def _create_move(self, current_document):
        _, resource = get_resource(
            self.workspace, self.document_uri, project=self.project
        )
        refactoring = move.create_move(
            self.project,
            resource,
            rope_offset(current_document, self.position),
        )
        if not isinstance(refactoring, move.MoveGlobal):
            raise Exception("Only global definitions can be moved")
        if refactoring.source != resource:
            raise Exception("Move a definition from the module that defines it")

        _, destination = get_resource(
            self.workspace, self.destination_uri, project=self.project
        )
        # rope only changes the files of the project: anything else would
        # lose the definition, or leave a second copy of it behind
        python_files = self.project.get_python_files()
        if resource not in python_files:
            raise Exception("The source must be a module of the project")
        if destination == resource or destination not in python_files:
            raise Exception("The destination must be another module of the project")

        move_checks.check_destination(
            self.project,
            resource,
            destination,
            current_document.source,
            refactoring.old_name,
        )
        return refactoring, destination

    @classmethod
    def get_code_actions(cls, workspace, document, position):
        """One action for each other module that is open in the editor"""
        actions = {}
        project = None
        for uri, destination in list(workspace.documents.items()):
            path = getattr(destination, "path", None)  # notebooks have no path
            if uri == document.uri or path is None or not path.endswith(".py"):
                continue
            try:
                relative = os.path.relpath(path, workspace.root_path)
            except ValueError:  # on Windows, a file on another drive
                continue
            if relative.split(os.sep)[0] == os.pardir:
                continue
            project = project or new_project(workspace)
            title = f"Move to {relative}"
            actions[title] = action = cls(
                workspace,
                document_uri=document.uri,
                position=position,
                destination_uri=uri,
            )
            action._project = project
        return actions


class GenerateCode(Command):
    """
    Given an undefined symbol under cursor, generate an empty
    variable/function/class/module/package
    """

    name = commands.COMMAND_GENERATE_CODE
    kind: CodeActionKind = "quickfix"

    document_uri: DocumentUri
    position: typing.Position
    generate_kind: str

    def validate(self, info):
        generate.create_generate(
            kind=self.generate_kind,
            project=self.project,
            resource=info.resource,
            offset=rope_offset(info.current_document, self.position),
        )

    def get_changes(self):
        current_document, resource = get_resource(self.workspace, self.document_uri)

        refactoring = generate.create_generate(
            kind=self.generate_kind,
            project=self.project,
            resource=resource,
            offset=rope_offset(current_document, self.position),
        )
        rope_changeset = refactoring.get_changes()
        return rope_changeset

    @classmethod
    def get_code_actions(cls, workspace, document, position):
        return {
            f"Generate {generate_kind}": cls(
                workspace,
                document_uri=document.uri,
                position=position,
                generate_kind=generate_kind,
            )
            for generate_kind in ["variable", "function", "class", "module", "package"]
        }
