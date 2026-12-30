import pytest
from pylsp import uris

from pylsp_rope import commands, plugin
from pylsp_rope.text import Position, rope_offset

SOURCE = "alpha = 1\r\nbeta = 2\r\n" + "\r\n" * 6 + "x = beta + alpha\r\nprint(x)\r\n"
BETA_POSITION = Position(8, SOURCE.splitlines()[8].index("beta"))


@pytest.fixture(autouse=True)
def enable_pylsp_rope_rename_plugin(config):
    config._plugin_settings["plugins"]["pylsp_rope"] = {"rename": True}
    return config


def open_crlf_document(workspace):
    path = workspace.root_path + "/crlf.py"
    with open(path, "w", newline="") as f:
        f.write(SOURCE)
    uri = uris.from_fs_path(path)
    workspace.put_document(uri, SOURCE)
    return workspace.get_document(uri)


def test_rope_offset_counts_crlf_as_one_character(workspace):
    document = open_crlf_document(workspace)

    offset = rope_offset(document, BETA_POSITION)

    assert SOURCE.replace("\r\n", "\n")[offset : offset + 4] == "beta"


def test_rename_in_crlf_document(config, workspace):
    document = open_crlf_document(workspace)

    response = plugin.pylsp_rename(config, workspace, document, BETA_POSITION, "NEW")

    new_text = "".join(c["newText"] for c in response["changes"][document.uri])
    assert "NEW = 2" in new_text
    assert "x = NEW + alpha" in new_text


def test_inline_in_crlf_document(config, workspace):
    document = open_crlf_document(workspace)

    plugin.pylsp_execute_command(
        config=config,
        workspace=workspace,
        command=commands.COMMAND_REFACTOR_INLINE,
        arguments=[{"document_uri": document.uri, "position": BETA_POSITION}],
    )

    edit = workspace._endpoint.request.call_args[0][1]["edit"]["changes"][document.uri]
    new_text = "".join(change["newText"] for change in edit)
    assert "x = 2 + alpha" in new_text
