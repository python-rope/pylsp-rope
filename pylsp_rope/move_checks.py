"""
Guards around rope's MoveGlobal.

Rope rewrites the simple cases correctly, but in others it produces code that
no longer imports or that behaves differently.  Those are refused here, so that
a code action never damages a project.
"""

import ast

from rope.base import libutils
from rope.base.change import ChangeContents

SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


# Names whose value depends on the module that the code is in
MODULE_NAMES = {"__name__", "__file__", "__doc__", "__package__", "__spec__"}
# Builtins that can look names up in the module by string
DYNAMIC = {"globals", "eval", "exec"}
# Decorators that do not register the definition anywhere
PLAIN_DECORATORS = {
    "contextlib.contextmanager",
    "dataclasses.dataclass",
    "functools.cache",
    "functools.lru_cache",
    "functools.total_ordering",
    "typing.final",
    "typing.runtime_checkable",
}


class UnsafeMove(Exception):
    pass


def check_definition(source_code, name):
    """Check that `name` is a self-contained top level function or class"""
    tree = ast.parse(source_code)
    definitions = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and node.name == name
    ]
    bindings = _bindings(tree)
    if len(definitions) != 1 or len(bindings[name]) != 1:
        raise UnsafeMove("Only a function or class that is defined once can be moved")
    if "*" in bindings:
        raise UnsafeMove("Cannot move out of a module that uses a star import")

    definition = definitions[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Global) and name in node.names:
            raise UnsafeMove(f"{name} is used in a global statement")
    for node in ast.walk(definition):
        if isinstance(node, ast.Global):
            raise UnsafeMove(f"{name} uses a global statement")
        if isinstance(node, ast.ImportFrom) and node.level:
            raise UnsafeMove(f"{name} contains a relative import")

    for decorator in definition.decorator_list:
        if _decorator_name(decorator, bindings) not in PLAIN_DECORATORS:
            raise UnsafeMove(f"{name} has a decorator that may register it")
    # rope rewrites __all__ wrongly, whether or not the name is listed in it
    if "__all__" in bindings:
        raise UnsafeMove("Cannot move out of a module that defines __all__")

    for used in _used_names(definition) - {name}:
        if used in MODULE_NAMES or (used in DYNAMIC and not bindings[used]):
            raise UnsafeMove(f"{name} uses {used}, which depends on its module")
        for binding in bindings.get(used, []):
            if isinstance(binding, ast.ImportFrom) and binding.level:
                raise UnsafeMove(f"{name} depends on {used}, a relative import")
            if not _is_absolute_import(binding):
                raise UnsafeMove(f"{name} depends on {used} from the same module")
    return definition


def check_destination(project, source, destination, source_code, name):
    """Check that the definition means the same thing in `destination`"""
    modname = libutils.modname(destination)
    if not all(part.isidentifier() for part in modname.split(".")):
        raise UnsafeMove(f"{destination.path} cannot be imported")
    folder = destination.parent
    if folder not in (project.root, source.parent) and not folder.has_child(
        "__init__.py"
    ):
        raise UnsafeMove(f"{folder.path} is not a package")

    definition = check_definition(source_code, name)
    source_bindings = _bindings(ast.parse(source_code))
    try:
        destination_bindings = _bindings(ast.parse(destination.read()))
    except SyntaxError as error:
        raise UnsafeMove(f"{destination.path} has a syntax error") from error
    if "*" in destination_bindings:
        raise UnsafeMove(f"{destination.path} uses a star import")
    if name in destination_bindings:
        raise UnsafeMove(f"{destination.path} already has a {name}")
    for used in _used_names(definition) - {name}:
        there = {_describe(node, used) for node in destination_bindings.get(used, [])}
        here = {_describe(node, used) for node in source_bindings.get(used, [])}
        if there and there != here:
            raise UnsafeMove(f"{used} means something else in {destination.path}")


def check_changes(project, source, destination, name, changeset):
    """Check the result of the move before any of it is applied"""
    new_contents = {
        change.resource: change.new_contents
        for change in changeset.changes
        if isinstance(change, ChangeContents)
    }
    old_module = libutils.modname(source)
    new_module = libutils.modname(destination)
    exported = _exports(project, old_module, name)
    added = _imported_from(
        new_contents.get(destination, ""), new_module, destination, old_module
    ) - _imported_from(destination.read(), new_module, destination, old_module)
    if added:
        names = ", ".join(sorted(added))
        raise UnsafeMove(f"{destination.path} would import {names} back")
    trees = {}
    for resource in project.get_python_files():
        content = new_contents.get(resource)
        try:
            tree = ast.parse(resource.read() if content is None else content)
            if content is not None:
                compile(content, resource.path, "exec")
        except SyntaxError as error:
            if content is None:
                continue
            raise UnsafeMove(f"The move would break {resource.path}") from error
        trees[libutils.modname(resource)] = (resource, tree)

    for modname, (resource, tree) in trees.items():
        if _still_uses(tree, modname, resource, old_module, name):
            raise UnsafeMove(f"{resource.path} would still use {old_module}.{name}")
        if resource in new_contents and resource != destination:
            top = new_module.split(".")[0]
            if any(
                not isinstance(node, (ast.Import, ast.ImportFrom))
                for node in _all_bindings(tree, top)
            ):
                raise UnsafeMove(f"{resource.path} already uses the name {top}")

    dropped = _dropped_imports(source, new_contents.get(source))
    if dropped:
        definition = check_definition(source.read(), name)
        unrelated = dropped - _used_names(definition)
        if unrelated or source.name == "__init__.py":
            names = ", ".join(sorted(unrelated or dropped))
            raise UnsafeMove(f"{source.path} would lose its import of {names}")
        for modname, (resource, tree) in trees.items():
            for alias in dropped:
                if _still_uses(tree, modname, resource, old_module, alias):
                    raise UnsafeMove(
                        f"{resource.path} imports {alias} through {old_module}"
                    )

    # rope also removes imports from the destination, such as a re-export of
    # something in the source
    lost = _dropped_imports(destination, new_contents.get(destination))
    if lost and destination.name == "__init__.py":
        names = ", ".join(sorted(lost))
        raise UnsafeMove(f"{destination.path} would lose its import of {names}")

    # a lost name can also be reached through a package or a variable, so any
    # attribute of the same name counts
    for resource, tree in trees.values():
        if resource != destination and _reads_attribute(tree, lost):
            names = ", ".join(sorted(lost))
            raise UnsafeMove(f"{resource.path} may read {names} from {new_module}")

    for importer, alias in exported + [(new_module, alias) for alias in lost]:
        for modname, (resource, tree) in trees.items():
            if _still_uses(tree, modname, resource, importer, alias):
                raise UnsafeMove(f"{resource.path} imports {alias} through {importer}")

    if new_module in _imports(trees, old_module):
        seen, pending = set(), [new_module]
        while pending:
            module = pending.pop()
            if module == old_module:
                raise UnsafeMove("The move would create an import cycle")
            if module not in seen:
                seen.add(module)
                pending.extend(_imports(trees, module))


def _exports(project, old_module, name):
    """The modules that import the name, and what they call it"""
    found = []
    for resource in project.get_python_files():
        try:
            tree = ast.parse(resource.read())
        except SyntaxError:
            continue
        modname = libutils.modname(resource)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if _absolute(node, modname, resource) != old_module:
                continue
            for alias in node.names:
                if alias.name != name:
                    continue
                if node.level:
                    raise UnsafeMove(
                        f"{resource.path} imports {name} with a relative import"
                    )
                found.append((modname, alias.asname or name))
    return found


def _reads_attribute(tree, names):
    return any(
        isinstance(node, ast.Attribute)
        and node.attr in names
        and ast.unparse(node.value) not in ("self", "cls")
        for node in ast.walk(tree)
    )


def _imported_from(source_code, modname, resource, old_module):
    return {
        alias.name
        for node in ast.walk(ast.parse(source_code))
        if isinstance(node, ast.ImportFrom)
        and _absolute(node, modname, resource) == old_module
        for alias in node.names
    }


def _dropped_imports(source, new_content):
    """The imported names that the source module would no longer have"""
    if new_content is None:
        return set()
    before, after = (
        {
            name
            for name, nodes in _bindings(ast.parse(content)).items()
            if any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in nodes)
        }
        for content in (source.read(), new_content)
    )
    return before - set(_bindings(ast.parse(new_content))) - after


def _decorator_name(node, bindings):
    """The full name of an imported decorator, such as functools.cache"""
    if isinstance(node, ast.Call):
        node = node.func
    first, _, rest = ast.unparse(node).partition(".")
    for binding in bindings[first]:
        if isinstance(binding, (ast.Import, ast.ImportFrom)):
            module, target = _describe(binding, first) or (None, None)
            return ".".join(part for part in (module, target, rest) if part)


def _bindings(tree):
    """Names bound at module level, mapped to the nodes that bind them"""
    bindings = {}

    def visit(node):
        for name in _bound_by(node):
            bindings.setdefault(name, []).append(node)
        if not isinstance(node, SCOPES):
            for child in ast.iter_child_nodes(node):
                visit(child)

    for statement in tree.body:
        visit(statement)
    return _Bindings(bindings)


class _Bindings(dict):
    def __missing__(self, key):
        return []


def _bound_by(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
        return [node.id]
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return [alias.asname or alias.name.split(".")[0] for alias in node.names]
    if isinstance(node, ast.ExceptHandler) and node.name:
        return [node.name]
    return []


def _all_bindings(tree, name):
    """Every node in any scope that binds `name`"""
    for node in ast.walk(tree):
        if name in _bound_by(node) or (isinstance(node, ast.arg) and node.arg == name):
            yield node


def _used_names(definition):
    """Every name that is mentioned, also inside string annotations"""
    names = set()
    for node in ast.walk(definition):
        if isinstance(node, ast.Name):
            names.add(node.id)
        for field in ("annotation", "returns"):
            annotation = getattr(node, field, None)
            if annotation is None:
                continue
            for part in ast.walk(annotation):
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    try:
                        names |= _used_names(ast.parse(part.value, mode="eval"))
                    except SyntaxError:
                        pass
    return names


def _is_absolute_import(node):
    return isinstance(node, ast.Import) or (
        isinstance(node, ast.ImportFrom) and node.level == 0
    )


def _describe(node, name):
    """What an import statement binds `name` to"""
    if not _is_absolute_import(node):
        return ("other", id(node))
    for alias in node.names:
        if (alias.asname or alias.name.split(".")[0]) == name:
            module = getattr(node, "module", None)
            target = alias.name if alias.asname or module else name
            return (module, target)


def _absolute(node, modname, resource):
    """The module that a ``from`` import refers to"""
    if not node.level:
        return node.module
    parts = modname.split(".")
    if resource.name == "__init__.py":
        parts.append("__init__")
    base = parts[: -node.level]
    return ".".join(base + ([node.module] if node.module else []))


def _still_uses(tree, modname, resource, old_module, name):
    aliases = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = _absolute(node, modname, resource)
            for alias in node.names:
                if module == old_module and alias.name in (name, "*"):
                    return True
                if f"{module}.{alias.name}".lstrip(".") == old_module:
                    aliases.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == old_module:
                    aliases.add(alias.asname or alias.name)
    return any(_looks_up(node, aliases, old_module, name) for node in ast.walk(tree))


def _looks_up(node, aliases, old_module, name):
    """Whether `node` still looks the name up in the old module"""
    if isinstance(node, ast.Attribute) and node.attr == name:
        value = node.value
        return ast.unparse(value) in aliases or (
            isinstance(value, ast.Call) and _is_string(value.args[:1], old_module)
        )
    if isinstance(node, ast.Call) and len(node.args) >= 2:
        return ast.unparse(node.args[0]) in aliases and _is_string(node.args[1:2], name)
    # such as mock.patch("module.name.method") or a "module:name" entry point
    if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
        return False
    return any(
        node.value == path or node.value.startswith(f"{path}.")
        for path in (f"{old_module}.{name}", f"{old_module}:{name}")
    )


def _is_string(nodes, value):
    return any(isinstance(node, ast.Constant) and node.value == value for node in nodes)


def _imports(trees, module):
    """The project modules that `module` imports when it is loaded"""
    resource, tree = trees[module]
    found = set()

    def visit(node):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _absolute(node, module, resource)
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names)
        if not isinstance(node, SCOPES[:2] + SCOPES[3:]):
            for child in ast.iter_child_nodes(node):
                visit(child)

    visit(tree)
    return found & set(trees)
