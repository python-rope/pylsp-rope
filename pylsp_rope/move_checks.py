"""
Guards around rope's MoveGlobal.

Rope rewrites the simple cases correctly, but in others it produces code that
no longer imports or that behaves differently.  Those are refused here, so that
a code action never damages a project.
"""

import ast
from itertools import takewhile
from typing import Dict, List, Set, Tuple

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
    modules: Dict[str, list] = {}  # several files can have the same module name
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
        trees[resource] = (libutils.modname(resource), tree)
        modules.setdefault(libutils.modname(resource), []).append(resource)

    for resource, (modname, tree) in trees.items():
        if _still_uses(tree, modname, resource, old_module, name):
            raise UnsafeMove(f"{resource.path} would still use {old_module}.{name}")
        if resource in new_contents and resource != destination:
            top = new_module.split(".")[0]
            if any(
                not isinstance(node, (ast.Import, ast.ImportFrom))
                for node in _all_bindings(tree, top)
            ):
                raise UnsafeMove(f"{resource.path} already uses the name {top}")

    _check_new_contents(source, destination, name, new_contents)

    dropped = _dropped_imports(source, new_contents.get(source))
    if dropped:
        definition = check_definition(source.read(), name)
        unrelated = dropped - _used_names(definition)
        if unrelated or source.name == "__init__.py":
            names = ", ".join(sorted(unrelated or dropped))
            raise UnsafeMove(f"{source.path} would lose its import of {names}")
        for resource, (modname, tree) in trees.items():
            for alias in dropped:
                if _still_uses(tree, modname, resource, old_module, alias):
                    raise UnsafeMove(
                        f"{resource.path} imports {alias} through {old_module}"
                    )

    # rope also removes imports from the other files that it changes, such as a
    # re-export of something in the source
    lost_imports: List[Tuple[str, str]] = []
    for changed, content in new_contents.items():
        if changed == source:
            continue
        modname = libutils.modname(changed)
        moved = {alias for importer, alias in exported if importer == modname}
        lost = _dropped_imports(changed, content) - moved
        if lost and changed.name == "__init__.py":
            names = ", ".join(sorted(lost))
            raise UnsafeMove(f"{changed.path} would lose its import of {names}")
        # a lost name can also be reached through a package or a variable, so
        # any attribute of the same name counts
        for resource, (_, tree) in trees.items():
            if resource != changed and _reads_attribute(tree, lost):
                names = ", ".join(sorted(lost))
                raise UnsafeMove(f"{resource.path} may read {names} from {modname}")
        lost_imports.extend((modname, alias) for alias in lost)

    for importer, alias in exported + lost_imports:
        for resource, (modname, tree) in trees.items():
            if _still_uses(tree, modname, resource, importer, alias):
                raise UnsafeMove(f"{resource.path} imports {alias} through {importer}")

    if new_module in _imports(source, trees, modules):
        seen, pending = set(), [destination]
        while pending:
            resource = pending.pop()
            if resource == source:
                raise UnsafeMove("The move would create an import cycle")
            if resource not in seen:
                seen.add(resource)
                for module in _imports(resource, trees, modules):
                    pending.extend(modules[module])


def _check_new_contents(source, destination, name, new_contents):
    """Check each changed file on its own, against what it was before"""
    old_module = libutils.modname(source)
    source_positions = _import_positions(source.read(), old_module, source, name)
    for resource, content in new_contents.items():
        modname = libutils.modname(resource)
        before = resource.read()
        old = _import_positions(before, modname, resource, name)
        new = _import_positions(content, modname, resource, name)
        # a new import must not come before the code that ran before the
        # imports that it replaces, or that it was copied from
        needed = max(
            (
                position
                for key, position in old.items()
                if key not in new
                or old_module in (key[0], key[1], f"{key[0]}.{key[1]}")
            ),
            default=0,
        )
        if resource == source:
            # the new module is loaded by the new import, so anything set up
            # for the definition has to happen before that
            needed = max(needed, _setup_position(before, name))
        if any(
            position < old.get(key, max(needed, source_positions.get(key, 0)))
            for key, position in new.items()
        ):
            raise UnsafeMove(
                f"{resource.path} would have an import above code that has to "
                "run first"
            )

        tree = ast.parse(content)
        if ast.get_docstring(tree) != ast.get_docstring(ast.parse(before)):
            raise UnsafeMove(
                f"The move would displace the docstring of {resource.path}"
            )
        # rope does not update string annotations
        unbound = set(_bindings(ast.parse(before))) - set(_bindings(tree))
        broken = {
            used
            for annotation in _string_annotations(tree)
            for used in _used_names(annotation)
            if used in unbound
        }
        if broken:
            names = ", ".join(sorted(broken))
            raise UnsafeMove(f"{resource.path} would not define {names}")


def _import_positions(source_code, modname, resource, name):
    """How many statements other than imports come before each import"""
    positions: Dict[tuple, int] = {}
    count = 0
    for statement in ast.parse(source_code).body:
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            module = None
            if isinstance(statement, ast.ImportFrom):
                module = _absolute(statement, modname, resource)
            for alias in statement.names:
                positions.setdefault((module, alias.name, alias.asname), count)
        # the moved definition and bare strings, such as docstrings, don't count
        elif getattr(statement, "name", None) != name and not (
            isinstance(statement, ast.Expr) and _is_text(statement.value)
        ):
            count += 1
    return positions


def _setup_position(source_code, name):
    """The position after the last statement that sets something up for `name`"""
    position, count = 0, 0
    body = ast.parse(source_code).body
    for statement in takewhile(lambda x: getattr(x, "name", None) != name, body):
        if isinstance(statement, (ast.Import, ast.ImportFrom)) or (
            isinstance(statement, ast.Expr) and _is_text(statement.value)
        ):
            continue
        count += 1
        # a call, or an assignment such as os.environ["MODE"] = "1"
        targets = getattr(statement, "targets", [])
        compound = (ast.If, ast.Try, ast.For, ast.While, ast.With, ast.AugAssign)
        if (
            isinstance(statement, ast.Expr)
            or any(isinstance(t, (ast.Attribute, ast.Subscript)) for t in targets)
            or isinstance(statement, compound)
            and any(
                isinstance(node, ast.Call)
                or isinstance(node, (ast.Attribute, ast.Subscript))
                and isinstance(node.ctx, ast.Store)
                for node in ast.walk(statement)
            )
        ):
            position = count
    return position


def _is_text(node):
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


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
    bindings: Dict[str, List[ast.AST]] = {}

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
    # an except clause, or a pattern of a match statement
    if type(node).__name__ in ("ExceptHandler", "MatchAs", "MatchStar", "MatchMapping"):
        bound = getattr(node, "name", getattr(node, "rest", None))
        return [bound] if bound else []
    return []


def _all_bindings(tree, name):
    """Every node in any scope that binds `name`"""
    for node in ast.walk(tree):
        if name in _bound_by(node) or (isinstance(node, ast.arg) and node.arg == name):
            yield node


def _used_names(definition):
    """Every name that is mentioned, also inside string annotations"""
    names = {node.id for node in ast.walk(definition) if isinstance(node, ast.Name)}
    for annotation in _string_annotations(definition):
        names |= _used_names(annotation)
    return names


def _string_annotations(tree):
    """The parsed contents of the string annotations in `tree`"""
    for node in ast.walk(tree):
        for field in ("annotation", "returns"):
            annotation = getattr(node, field, None)
            if annotation is None:
                continue
            for part in ast.walk(annotation):
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    try:
                        yield ast.parse(part.value, mode="eval")
                    except SyntaxError:
                        pass


def _is_absolute_import(node):
    return isinstance(node, ast.Import) or (
        isinstance(node, ast.ImportFrom) and node.level == 0
    )


def _describe(node, name):
    """What an import statement binds `name` to"""
    if not _is_absolute_import(node):
        return ("other", id(node))
    alias = next(
        alias
        for alias in node.names
        if (alias.asname or alias.name.split(".")[0]) == name
    )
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
    nodes = list(ast.walk(tree))
    for annotation in _string_annotations(tree):
        nodes.extend(ast.walk(annotation))
    for node in nodes:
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
    return any(_looks_up(node, aliases, old_module, name) for node in nodes)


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


def _imports(resource, trees, modules):
    """The project modules that `resource` imports when it is loaded"""
    modname, tree = trees[resource]
    found: Set[str] = set()

    def visit(node):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _absolute(node, modname, resource)
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names)
        if not isinstance(node, SCOPES[:2] + SCOPES[3:]):
            for child in ast.iter_child_nodes(node):
                visit(child)

    visit(tree)
    return found & set(modules)
