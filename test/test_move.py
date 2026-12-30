import os
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest
from pylsp import uris
from rope.base.change import ChangeContents, ChangeSet
from rope.base.project import Project

from pylsp_rope import commands, move_checks, plugin
from pylsp_rope.text import Range


def open_module(workspace, name, source):
    path = Path(workspace.root_path) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(source))
    uri = uris.from_fs_path(str(path))
    workspace.put_document(uri, path.read_text())
    return workspace.get_document(uri)


def move_actions(config, workspace, document, line, word, context):
    column = document.lines[line].index(word)
    response = plugin.pylsp_code_actions(
        config=config,
        workspace=workspace,
        document=document,
        range=Range((line, column), (line, column)),
        context=context,
    )
    return [
        action
        for action in response
        if action["command"]
        and action["command"]["command"] == commands.COMMAND_REFACTOR_MOVE
    ]


def run(config, workspace, arguments):
    plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=commands.COMMAND_REFACTOR_MOVE,
        arguments=arguments,
    )


def apply_edits(workspace):
    """The new text of each document in the last applyEdit request"""
    changes = workspace._endpoint.request.call_args[0][1]["edit"]["changes"]
    result = {}
    for uri, edits in changes.items():
        document = workspace.get_document(uri)
        source = document.source
        for edit in reversed(edits):
            start = document.offset_at_position(edit["range"]["start"])
            end = document.offset_at_position(edit["range"]["end"])
            source = source[:start] + edit["newText"] + source[end:]
        result[Path(uris.to_fs_path(uri)).name] = source
    return result


def test_move_function_and_update_imports(config, workspace, code_action_context):
    source = open_module(
        workspace,
        "source.py",
        """\
        def helper():
            return 1
        """,
    )
    open_module(workspace, "target.py", "")
    open_module(
        workspace,
        "user.py",
        """\
        from source import helper

        print(helper())
        """,
    )

    actions = move_actions(config, workspace, source, 0, "helper", code_action_context)
    action = next(a for a in actions if a["title"] == "Move to target.py")
    assert action["kind"] == "refactor.move"
    run(config, workspace, action["command"]["arguments"])

    new = apply_edits(workspace)
    assert "def helper" not in new["source.py"]
    assert "def helper():\n    return 1" in new["target.py"]
    assert "import target" in new["user.py"]
    assert "print(target.helper())" in new["user.py"]


@pytest.mark.parametrize(
    "line, word",
    [
        (1, "method"),
        (3, "local"),
    ],
)
def test_move_not_offered_for_nested_names(
    config, workspace, code_action_context, line, word
):
    source = open_module(
        workspace,
        "source.py",
        """\
        class A:
            def method(self):
                pass
            local = 1
        """,
    )
    open_module(workspace, "target.py", "")

    actions = move_actions(config, workspace, source, line, word, code_action_context)

    assert actions == []


def test_move_not_offered_for_an_imported_name(config, workspace, code_action_context):
    open_module(workspace, "source.py", "def helper():\n    pass\n")
    user = open_module(workspace, "user.py", "from source import helper\n")
    open_module(workspace, "target.py", "")

    actions = move_actions(config, workspace, user, 0, "helper", code_action_context)

    assert actions == []


def test_move_not_offered_to_a_module_that_has_the_name(
    config, workspace, code_action_context
):
    source = open_module(workspace, "source.py", "def helper():\n    pass\n")
    open_module(workspace, "target.py", "def helper():\n    return 2\n")

    actions = move_actions(config, workspace, source, 0, "helper", code_action_context)

    assert actions == []


@pytest.mark.parametrize("destination", ["notes.txt", ".ropeproject/hidden.py"])
def test_move_to_a_file_rope_would_not_write_is_refused(config, workspace, destination):
    source = open_module(workspace, "source.py", "def helper():\n    pass\n")
    target = open_module(workspace, destination, "")

    run(
        config,
        workspace,
        [
            {
                "document_uri": source.uri,
                "position": {"line": 0, "character": 4},
                "destination_uri": target.uri,
            }
        ],
    )

    workspace._endpoint.request.assert_not_called()
    message = str(workspace._endpoint.notify.call_args)
    assert "must be another module of the project" in message


def write_edits(workspace):
    changes = workspace._endpoint.request.call_args[0][1]["edit"]["changes"]
    for uri, text in zip(changes, apply_edits(workspace).values()):
        Path(uris.to_fs_path(uri)).write_text(text)


def write_edits_in_place(workspace):
    changes = workspace._endpoint.request.call_args[0][1]["edit"]["changes"]
    for uri, edits in changes.items():
        document = workspace.get_document(uri)
        source = document.source
        for edit in reversed(edits):
            start = document.offset_at_position(edit["range"]["start"])
            end = document.offset_at_position(edit["range"]["end"])
            source = source[:start] + edit["newText"] + source[end:]
        Path(uris.to_fs_path(uri)).write_text(source)


def run_python(workspace, module):
    # -B: a stale .pyc can hide an edit that keeps the size of a file
    return subprocess.run(
        [sys.executable, "-B", "-c", f"import {module}"],
        cwd=workspace.root_path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def move_helper(config, workspace, source, word="helper", to="target"):
    defined = (f"def {word}", f"class {word}", f"{word},")
    line = next(
        i for i, text in enumerate(source.lines) if any(d in text for d in defined)
    )
    run(
        config,
        workspace,
        [
            {
                "document_uri": source.uri,
                "position": {
                    "line": line,
                    "character": source.lines[line].index(word),
                },
                "destination_uri": uris.from_fs_path(
                    str(Path(workspace.root_path) / f"{to}.py")
                ),
            }
        ],
    )


def test_moved_program_behaves_the_same(config, workspace):
    source = open_module(
        workspace,
        "source.py",
        """\
        import json


        def helper():
            return json.dumps([1])


        def keep():
            return helper()
        """,
    )
    open_module(workspace, "target.py", "import os\n")
    open_module(
        workspace,
        "user.py",
        """\
        from source import helper, keep

        print(helper(), keep())
        """,
    )

    move_helper(config, workspace, source)
    write_edits(workspace)

    assert run_python(workspace, "user") == "[1] [1]\n"


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {"source": "K = 2\ndef helper():\n    return K\n"}, id="uses-a-global"
        ),
        pytest.param(
            {"source": "def helper():\n    pass\ndef helper():\n    pass\n"},
            id="defined-twice",
        ),
        pytest.param(
            {"source": "helper, b = 1, 2\n"},
            id="variable",
        ),
        pytest.param(
            {"source": "def helper():\n    global n\n    n = 1\n"},
            id="global-statement",
        ),
        pytest.param(
            {
                "source": "def helper():\n    return json.dumps(1)\n",
                "target": "json = None\n",
            },
            id="builtin-or-unknown-name-bound-in-destination",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\n",
                "user": "def use():\n    from source import helper as h\n    h()\n",
            },
            id="local-import-not-updated",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\n",
                "user": "from .source import helper\n",
            },
            id="relative-import-not-updated",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\n",
                "user": "from source import helper\ndef use(target):\n    helper()\n",
            },
            id="importer-uses-the-module-name",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\ndef x():\n    pass\nhelper()\n",
                "target": "import source\nsource.x()\n",
            },
            id="import-cycle",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\n",
                "api": "from source import helper\n",
                "user": "from api import helper\nhelper()\n",
            },
            id="re-export-removed",
        ),
        pytest.param(
            {"source": "import other\ndef helper():\n    pass\n", "other": ""},
            id="unrelated-import-dropped",
        ),
        pytest.param(
            {
                "source": (
                    "from json import dumps\ndef helper():\n    return dumps(1)\n"
                ),
                "user": "from source import dumps\n",
            },
            id="import-used-through-the-source",
        ),
        pytest.param(
            {
                "source": "class helper:\n    pass\n",
                "user": "name = 'source.helper.send'\n",
            },
            id="patched-method-by-string",
        ),
        pytest.param(
            {"source": "def helper():\n    pass\n", "user": "name = 'source:helper'\n"},
            id="entry-point-string",
        ),
        pytest.param(
            {
                "source": "from .other import X\ndef helper():\n    return X\n",
                "other": "X = 1\n",
            },
            id="relative-dependency",
        ),
        pytest.param(
            {"source": "def helper():\n    pass\n", "target": "def (:\n"},
            id="destination-syntax-error",
        ),
        pytest.param(
            {
                "source": (
                    "from __future__ import annotations\n"
                    "from typing import TYPE_CHECKING\n"
                    "if TYPE_CHECKING:\n"
                    "    from decimal import Decimal\n"
                    "def helper(x: Decimal):\n"
                    "    pass\n"
                )
            },
            id="type-checking-import",
        ),
        pytest.param(
            {"source": "__all__ = ['helper']\ndef helper():\n    pass\n"},
            id="listed-in-all",
        ),
        pytest.param(
            {"source": "def helper():\n    return __name__\n"},
            id="module-name",
        ),
        pytest.param(
            {"source": "class H:\n    pass\ndef helper(x: 'H'):\n    pass\n"},
            id="string-annotation",
        ),
        pytest.param(
            {"source": "X = 1\ndef helper():\n    return globals()['X']\n"},
            id="globals",
        ),
        pytest.param(
            {
                "source": "from reg import add\n@add\ndef helper():\n    pass\n",
                "reg": "def add(f):\n    return f\n",
            },
            id="registry-decorator",
        ),
        pytest.param(
            {"source": "@staticmethod\ndef helper():\n    pass\n"},
            id="builtin-decorator",
        ),
        pytest.param(
            {"source": "def add(f):\n    return f\n@add\ndef helper():\n    pass\n"},
            id="local-decorator",
        ),
        pytest.param(
            {
                "source": "def helper():\n    return json\nimport os, json\n",
                "target": "import os, json\n\njson = None\n",
            },
            id="name-rebound-after-a-shared-import",
        ),
        pytest.param(
            {"source": "def helper():\n    pass\n", "user": "name = 'source.helper'\n"},
            id="patched-by-string",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\n",
                "user": "import source\ngetattr(source, 'helper')\n",
            },
            id="getattr",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\n",
                "user": "import importlib\nimportlib.import_module('source').helper\n",
            },
            id="import-module",
        ),
        pytest.param(
            {"source": "from os import *\ndef helper():\n    pass\n"},
            id="star-import-in-source",
        ),
        pytest.param(
            {"source": "def helper():\n    pass\ndef f():\n    global helper\n"},
            id="rebound-through-global",
        ),
        pytest.param(
            {"source": "def helper():\n    from .other import X\n", "other": "X = 1\n"},
            id="relative-import-inside",
        ),
        pytest.param(
            {"source": "def helper():\n    pass\n", "target": "from os import *\n"},
            id="star-import-in-destination",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\ndef x():\n    pass\nhelper()\n",
                "target": "from source import x\nx()\n",
            },
            id="import-cycle-through-from-import",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\ndef x():\n    pass\n",
                "target": "from source import x\n",
                "user": "from target import x\nx()\n",
            },
            id="re-export-removed-from-destination",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\ndef x():\n    pass\n",
                "target": "from source import x\n",
                "user": "import target\nt = target\nt.x()\n",
            },
            id="re-export-read-through-a-variable",
        ),
        pytest.param(
            {
                "source": "def helper():\n    pass\ndef x():\n    pass\n",
                "target": "from source import x\n",
                "user": "import sys\nimport target\nsys.modules['target'].x()\n",
            },
            id="re-export-read-through-sys-modules",
        ),
    ],
)
def test_unsafe_moves_change_nothing(config, workspace, files):
    documents = {
        name: open_module(workspace, f"{name}.py", text)
        for name, text in {"target": "", **files}.items()
    }
    source = documents["source"]

    move_helper(config, workspace, source)

    workspace._endpoint.request.assert_not_called()
    assert "pylsp-rope:" in str(workspace._endpoint.notify.call_args)


def test_move_is_offered_to_a_module_created_later(
    config, workspace, code_action_context
):
    source = open_module(workspace, "source.py", "def helper():\n    pass\n")
    move_actions(config, workspace, source, 0, "helper", code_action_context)
    open_module(workspace, "late.py", "")

    actions = move_actions(config, workspace, source, 0, "helper", code_action_context)

    assert [action["title"] for action in actions] == ["Move to late.py"]


def test_move_with_a_plain_decorator_and_annotations(config, workspace):
    source = open_module(
        workspace,
        "source.py",
        """\
        from functools import lru_cache
        from decimal import Decimal


        @lru_cache(maxsize=None)
        def helper(x: "Decimal") -> Decimal:
            return x
        """,
    )
    open_module(workspace, "target.py", "")
    open_module(
        workspace,
        "user.py",
        "from source import helper\nprint(helper(2))\n",
    )

    move_helper(config, workspace, source, word="helper")
    write_edits(workspace)

    assert run_python(workspace, "user") == "2\n"


def test_move_not_offered_for_a_variable(config, workspace, code_action_context):
    source = open_module(workspace, "source.py", "x = 1\n")
    open_module(workspace, "target.py", "")

    assert move_actions(config, workspace, source, 0, "x", code_action_context) == []


@pytest.mark.parametrize(
    "destination, message",
    [
        ("my-target.py", "cannot be imported"),
        ("folder/target.py", "is not a package"),
    ],
)
def test_move_to_an_unimportable_module_is_refused(
    config, workspace, destination, message
):
    source = open_module(workspace, "source.py", "def helper():\n    pass\n")
    open_module(workspace, destination, "")

    move_helper(config, workspace, source, to=destination[: -len(".py")])

    workspace._endpoint.request.assert_not_called()
    assert message in str(workspace._endpoint.notify.call_args)


def test_move_that_drops_a_package_re_export_is_refused(config, workspace):
    source = open_module(
        workspace, "source.py", "def helper():\n    pass\ndef x():\n    pass\n"
    )
    open_module(workspace, "target/__init__.py", "from source import x\n")

    move_helper(config, workspace, source, to="target/__init__")

    workspace._endpoint.request.assert_not_called()
    assert "would lose its import of x" in str(workspace._endpoint.notify.call_args)


def test_move_from_outside_the_project_is_refused(config, workspace):
    source = open_module(workspace, ".ropeproject/hidden.py", "def helper(): pass\n")
    open_module(workspace, "target.py", "")

    move_helper(config, workspace, source)

    workspace._endpoint.request.assert_not_called()
    assert "must be a module of the project" in str(
        workspace._endpoint.notify.call_args
    )


def test_move_into_a_module_that_uses_the_definition(config, workspace):
    source = open_module(
        workspace,
        "source.py",
        "def helper():\n    return 1\n\n\ndef keep():\n    return 2\n",
    )
    open_module(workspace, "target.py", "import source\n\nprint(source.helper())\n")
    open_module(
        workspace,
        "user.py",
        """\
        import target


        class A:
            def __init__(self):
                self.source = 1
                print(self.source)


        A()
        """,
    )

    move_helper(config, workspace, source)
    write_edits_in_place(workspace)

    assert run_python(workspace, "user") == "1\n1\n"


def test_move_of_an_imported_name_is_refused(config, workspace):
    open_module(workspace, "source.py", "def helper():\n    pass\n")
    user = open_module(workspace, "user.py", "from source import helper\n")
    open_module(workspace, "target.py", "")

    run(
        config,
        workspace,
        [
            {
                "document_uri": user.uri,
                "position": {"line": 0, "character": 19},
                "destination_uri": uris.from_fs_path(
                    str(Path(workspace.root_path) / "target.py")
                ),
            }
        ],
    )

    workspace._endpoint.request.assert_not_called()
    message = str(workspace._endpoint.notify.call_args)
    assert "from the module that defines it" in message


def test_unrelated_code_does_not_block_a_move(config, workspace):
    source = open_module(
        workspace,
        "source.py",
        """\
        try:
            LIMIT = int("1")
        except ValueError as error:
            pass


        def helper(x: "not a type") -> int:
            return 1
        """,
    )
    open_module(workspace, "target.py", "")
    open_module(workspace, "user.py", "from source import helper\nprint(helper(0))\n")

    move_helper(config, workspace, source)
    write_edits(workspace)

    assert run_python(workspace, "user") == "1\n"


def test_move_between_modules_of_a_package(config, workspace):
    open_module(workspace, "pkg/__init__.py", "from . import other\n")
    open_module(workspace, "pkg/other.py", "")
    source = open_module(
        workspace,
        "pkg/source.py",
        "def helper():\n    return 1\n\n\ndef keep():\n    return 2\n",
    )
    open_module(workspace, "pkg/target.py", "")
    open_module(
        workspace,
        "user.py",
        "from pkg import source\nprint(source.helper(), source.keep())\n",
    )

    move_helper(config, workspace, source, to="pkg/target")
    write_edits_in_place(workspace)

    assert run_python(workspace, "user") == "1 2\n"


@pytest.mark.parametrize(
    "new_contents, refusal",
    [
        ({"user.py": "def (:\n"}, "would break user.py"),
        ({"target.py": "def helper():\n    pass\n"}, None),
    ],
)
def test_changes_are_checked_before_they_are_applied(
    config, workspace, new_contents, refusal
):
    for name in ("source.py", "target.py", "user.py"):
        open_module(workspace, name, "")
    open_module(workspace, "broken.py", "def (:\n")
    project = Project(workspace.root_path)
    changes = ChangeSet("move")
    for name, content in new_contents.items():
        changes.add_change(ChangeContents(project.get_resource(name), content))
    arguments = (
        project,
        project.get_resource("source.py"),
        project.get_resource("target.py"),
        "helper",
        changes,
    )

    if refusal:
        with pytest.raises(move_checks.UnsafeMove, match=refusal):
            move_checks.check_changes(*arguments)
    else:
        move_checks.check_changes(*arguments)


def assert_refused(config, workspace, files, message):
    """
    Move `helper` to target.py.  If the edits are offered anyway, apply them and
    run the program, so that a failure shows what the move would have broken.
    """
    documents = {
        name: open_module(workspace, name, text)
        for name, text in {"target.py": "", **files}.items()
    }
    before = run_python(workspace, "user")

    move_helper(config, workspace, documents["source.py"])

    if workspace._endpoint.request.called:
        write_edits_in_place(workspace)
        assert run_python(workspace, "user") == before
    workspace._endpoint.request.assert_not_called()
    assert message in str(workspace._endpoint.notify.call_args)


HELPER = "def helper():\n    return 1\n"


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {
                "source.py": HELPER,
                "lib/dep.py": "",
                "user.py": """\
                    import sys
                    sys.path.insert(0, "lib")
                    from source import helper
                    import dep
                    print(helper())
                    """,
            },
            id="path-set-up-in-an-importer",
        ),
        pytest.param(
            {
                "source.py": HELPER,
                "user.py": """\
                    import os
                    os.environ["MODE"] = "1"
                    import settings
                    from source import helper
                    print(helper(), settings.MODE)
                    """,
                "settings.py": "import os\nMODE = os.environ['MODE']\n",
            },
            id="environment-set-up-in-an-importer",
        ),
        pytest.param(
            {
                "source.py": """\
                    import os
                    os.environ["MODE"] = "1"
                    import settings


                    def helper():
                        return 1


                    def keep():
                        return helper(), settings.MODE
                    """,
                "settings.py": "import os\nMODE = os.environ['MODE']\n",
                "user.py": "import source\nprint(source.keep())\n",
            },
            id="environment-set-up-in-the-source",
        ),
        pytest.param(
            {
                "source.py": """\
                    import os
                    if "MODE" not in os.environ:
                        os.environ["MODE"] = "1"


                    class helper:
                        mode = os.environ["MODE"]


                    def keep():
                        return helper.mode
                    """,
                "user.py": "import source\nprint(source.keep())\n",
            },
            id="environment-set-up-inside-an-if",
        ),
        pytest.param(
            {
                "source.py": """\
                    import sys
                    sys.path.insert(0, "lib")
                    import dep


                    def helper():
                        return dep.X
                    """,
                "lib/dep.py": "X = 1\n",
                "user.py": "from source import helper\nprint(helper())\n",
            },
            id="definition-needs-the-path-set-up-in-the-source",
        ),
        pytest.param(
            {
                "source.py": HELPER,
                "target.py": """\
                    import os
                    os.environ["MODE"] = "1"
                    import settings
                    """,
                "settings.py": "import os\nMODE = os.environ['MODE']\n",
                "user.py": "import target\nfrom source import helper\n",
            },
            id="environment-set-up-in-the-destination",
        ),
        pytest.param(
            {
                "source.py": """\
                    import os
                    os.environ["MODE"] = "1"


                    class helper:
                        mode = os.environ["MODE"]


                    def keep():
                        return helper.mode
                    """,
                "user.py": "import source\nprint(source.keep())\n",
            },
            id="definition-reads-what-the-source-sets-up",
        ),
    ],
)
def test_move_that_hoists_an_import_over_code_is_refused(config, workspace, files):
    assert_refused(config, workspace, files, "above code that has to run first")


@pytest.mark.parametrize(
    "reader",
    [
        "from api import keep\nprint(keep())\n",
        "import api\nprint(api.keep())\n",
        "import api\nmodule = api\nprint(module.keep())\n",
    ],
)
def test_move_that_drops_an_import_of_an_importer_is_refused(config, workspace, reader):
    files = {
        "source.py": HELPER + "def keep():\n    return 2\n",
        "api.py": "from source import helper, keep\nX = helper()\n",
        "user.py": reader,
    }

    assert_refused(config, workspace, files, "keep")


def test_move_that_drops_a_re_export_of_a_package_is_refused(config, workspace):
    files = {
        "source.py": HELPER + "def keep():\n    return 2\n",
        "api/__init__.py": "from source import helper, keep\nX = helper()\n",
        "user.py": "import api\n",
    }

    assert_refused(config, workspace, files, "would lose its import of keep")


def test_move_above_a_docstring_is_refused(config, workspace):
    files = {
        "source.py": HELPER,
        "target.py": '"""Doc."""\n',
        "user.py": "import target\nfrom source import helper\nprint(target.__doc__)\n",
    }

    assert_refused(config, workspace, files, "docstring")


@pytest.mark.parametrize(
    "importer",
    [
        'from source import helper\nx: "helper" = None\n',
        'from source import helper\ndef f(x: "helper"): pass\nhelper()\n',
        'import source\ndef f() -> "source.helper": pass\n',
        'import source as s\ny = s.keep\nx: "s.helper" = None\n',
    ],
)
def test_move_that_breaks_a_string_annotation_is_refused(config, workspace, importer):
    files = {
        "source.py": HELPER + "def keep():\n    return 2\n",
        "user.py": "import sys, typing\n"
        + importer
        + "typing.get_type_hints(sys.modules[__name__])\n"
        + "f = globals().get('f')\nif f: typing.get_type_hints(f)\n",
    }

    assert_refused(config, workspace, files, "user.py")
    assert "above code" not in str(workspace._endpoint.notify.call_args)


def test_move_that_breaks_an_annotation_in_the_source_is_refused(config, workspace):
    files = {
        "source.py": "import typing\n"
        + HELPER
        + 'def keep(x: "helper" = None):\n    return helper()\n'
        + "typing.get_type_hints(keep)\n",
        "user.py": "import source\n",
    }

    assert_refused(config, workspace, files, "source.py would not define helper")


@pytest.mark.parametrize(
    "pattern",
    ["case K:", "case [*K]:", "case {**K}:", "case 1 as K:"],
)
def test_move_that_uses_a_name_bound_by_match_is_refused(config, workspace, pattern):
    subject = {"case [*K]:": "[1]", "case {**K}:": "{}"}.get(pattern, "1")
    files = {
        "source.py": f"match {subject}:\n    {pattern}\n        pass\n"
        "def helper():\n    return K\n",
        "user.py": "from source import helper\nprint(helper())\n",
    }

    assert_refused(config, workspace, files, "from the same module")


@pytest.mark.parametrize("bad, good", [("a", "b"), ("b", "a")])
def test_modules_with_the_same_name_are_all_checked(config, workspace, bad, good):
    files = {
        "source.py": HELPER,
        f"{bad}/run.py": "def f():\n    from source import helper\n    helper()\n",
        f"{good}/run.py": "",
        "user.py": f"from {bad}.run import f\nf()\n",
    }

    assert_refused(config, workspace, files, f"{bad}/run.py")


def test_ordinary_move_is_accepted(config, workspace):
    source = open_module(
        workspace,
        "source.py",
        '''\
        """Source."""
        import json
        import logging

        logger = logging.getLogger(__name__)


        def helper() -> str:
            return json.dumps([1])


        def keep():
            return helper()
        ''',
    )
    open_module(
        workspace,
        "target.py",
        '''\
        """Target."""
        import os

        SEPARATOR = os.sep


        def other():
            return 2
        ''',
    )
    open_module(
        workspace,
        "api.py",
        "from source import helper, keep\nVALUE = helper(), keep()\n",
    )
    open_module(
        workspace,
        "user.py",
        """\
        import sys

        from api import VALUE
        import source
        import target

        sys.path.append("lib")
        print(source.helper(), source.keep(), VALUE, target.__doc__)
        """,
    )
    before = run_python(workspace, "user")

    move_helper(config, workspace, source)
    write_edits_in_place(workspace)

    assert run_python(workspace, "user") == before


def test_move_in_a_document_with_windows_newlines(
    config, workspace, code_action_context
):
    path = Path(workspace.root_path) / "source.py"
    text = "\r\n" * 20 + "def helper():\r\n    return 1\r\n"
    path.write_bytes(text.encode())
    uri = uris.from_fs_path(str(path))
    workspace.put_document(uri, text)
    source = workspace.get_document(uri)
    open_module(workspace, "target.py", "")
    open_module(workspace, "user.py", "from source import helper\nprint(helper())\n")

    actions = move_actions(config, workspace, source, 20, "helper", code_action_context)
    run(config, workspace, actions[0]["command"]["arguments"])
    write_edits_in_place(workspace)

    assert run_python(workspace, "user") == "1\n"


@pytest.mark.parametrize("error", [None, ValueError("path is on mount 'D:'")])
def test_open_files_outside_the_workspace_are_not_offered(
    config, workspace, code_action_context, tmp_path_factory, monkeypatch, error
):
    source = open_module(workspace, "source.py", HELPER)
    open_module(workspace, "target.py", "")
    outside = tmp_path_factory.mktemp("outside") / "other.py"
    outside.write_text("")
    workspace.put_document(uris.from_fs_path(str(outside)), "")
    relpath = os.path.relpath

    def windows_relpath(path, start=os.curdir):
        if error and str(path) == str(outside):
            raise error
        return relpath(path, start)

    monkeypatch.setattr(os.path, "relpath", windows_relpath)

    actions = move_actions(config, workspace, source, 0, "helper", code_action_context)

    assert [action["title"] for action in actions] == ["Move to target.py"]


def test_move_to_a_module_with_shared_dependencies(config, workspace):
    source = open_module(
        workspace,
        "source.py",
        HELPER + "def x():\n    return 2\n\n\nhelper()\n",
    )
    open_module(workspace, "shared.py", "")
    open_module(workspace, "a.py", "import shared\n")
    open_module(workspace, "b.py", "import shared\n")
    open_module(workspace, "target.py", "import a\nimport b\n")
    open_module(workspace, "user.py", "import source\nprint(source.x())\n")

    move_helper(config, workspace, source)
    write_edits_in_place(workspace)

    assert run_python(workspace, "user") == "2\n"
