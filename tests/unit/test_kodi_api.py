"""The fakes and the addon use only Kodi API names that exist in Kodi 20 and 21 (tasks T167).

``tests/fakes/kodi_api.json`` lists the names of the modules ``xbmc``, ``xbmcaddon``, ``xbmcgui``,
``xbmcplugin`` and ``xbmcvfs`` that the fakes provide or production uses, each checked in the
Kodi 20.5-Nexus and 21.3-Omega sources. A hand-written fake once offered
``xbmcgui.ACTION_REMOTE_0``, which Kodi does not have, so production code using it passed Tier 1
and crashed on Kodi 21.3 (research R20 addendum, 2026-11-16).

Fake-only helpers live in ``fakekodi``, never in the ``xbmc*`` fakes; test-only attributes of fake
objects are named ``fake_*``. A fake accepts exactly the parameters Kodi's binding does.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, cast

import pytest

_REPO = Path(__file__).resolve().parents[2]
_FAKES = _REPO / "tests" / "fakes"
_API_FILE = _FAKES / "kodi_api.json"
_API: dict[str, Any] = json.loads(_API_FILE.read_text(encoding="utf-8"))
_KODI_MODULES = ("xbmc", "xbmcaddon", "xbmcgui", "xbmcplugin", "xbmcvfs")
_KINDS = ("constants", "functions", "classes")

# (parameter, what is wrong with it)
_ParamProblem = Tuple[str, str]


def _parameter_problems(
    index: int, param: inspect.Parameter, kodi: Sequence[str], nokwds: bool
) -> list[_ParamProblem]:
    """Compare one fake parameter with Kodi's parameter at the same position.

    Args:
        index: The parameter's position, ``self`` not counted.
        param: The fake's parameter.
        kodi: Kodi's parameters; a trailing ``=`` marks an optional one.
        nokwds: Whether Kodi ignores keyword arguments here.

    Returns:
        The parameter's problems.
    """
    if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
        stars = "*" if param.kind is param.VAR_POSITIONAL else "**"
        return [
            (stars + param.name, "Kodi rejects unknown arguments; the fake must not swallow them")
        ]
    if index >= len(kodi) or kodi[index].rstrip("=") != param.name:
        kodi_name = kodi[index] if index < len(kodi) else "none"
        return [(param.name, f"Kodi's parameter {index + 1} is {kodi_name}")]
    problems: list[_ParamProblem] = []
    if not kodi[index].endswith("=") and param.default is not param.empty:
        problems.append((param.name, "Kodi requires it; the fake gives it a default"))
    if nokwds and param.kind is not param.POSITIONAL_ONLY:
        problems.append((param.name, "Kodi ignores keywords here (python:nokwds): positional-only"))
    return problems


def _signature_problems(
    function: Callable[..., object], kodi: Sequence[str], nokwds: bool
) -> list[_ParamProblem]:
    """Find where a fake's parameters accept calls that Kodi's would reject or mishandle.

    Args:
        function: The fake function, method (a leading ``self`` is skipped), or class.
        kodi: Kodi's parameter names in order; a trailing ``=`` marks an optional one.
        nokwds: Whether Kodi ignores keyword arguments here (``python:nokwds``).

    Returns:
        One ``(parameter, problem)`` per problem; empty if the fake is as strict as Kodi.
    """
    params = list(inspect.signature(function).parameters.values())
    if params and params[0].name == "self":
        params = params[1:]
    problems: list[_ParamProblem] = []
    for index, param in enumerate(params):
        problems += _parameter_problems(index, param, kodi, nokwds)
    names = {param.name for param in params}
    required = [name for name in kodi if not name.endswith("=")]
    problems += [
        (name, "Kodi requires it; the fake omits it") for name in required if name not in names
    ]
    return problems


@pytest.mark.parametrize(
    ("fake", "kodi", "nokwds", "want"),
    [
        (lambda heading, message="": None, ["heading", "message="], False, []),
        (lambda heading: None, ["heading", "message="], False, []),
        (lambda self, key: None, ["key"], False, []),
        (lambda: None, [], False, []),
        (lambda a, b="", isMedia=False: None, ["a", "b="], False, ["isMedia"]),
        (lambda heading, msg="": None, ["heading", "message="], False, ["msg"]),
        (lambda message, heading: None, ["heading", "message"], False, ["message", "heading"]),
        (lambda heading, **kwargs: None, ["heading"], False, ["**kwargs"]),
        (lambda *args: None, [], False, ["*args"]),
        (lambda heading, message="": None, ["heading", "message"], False, ["message"]),
        (lambda: None, ["x", "y", "w="], False, ["x", "y"]),
        (lambda existingWindowId=-1: None, ["existingWindowId="], True, ["existingWindowId"]),
        (lambda existingWindowId=-1, /: None, ["existingWindowId="], True, []),
    ],
    ids=[
        "same",
        "omits-trailing-optional",
        "skips-self",
        "no-parameters",
        "extra-parameter",
        "renamed",
        "reordered",
        "swallows-keywords",
        "swallows-positionals",
        "optional-where-kodi-requires",
        "omits-required",
        "keyword-where-kodi-ignores-keywords",
        "positional-only-where-kodi-ignores-keywords",
    ],
)
def test_signature_problems_name_each_parameter_kodi_would_not_accept(
    fake: Callable[..., object], kodi: list[str], nokwds: bool, want: list[str]
) -> None:
    """Each parameter a call could use against the fake but not against Kodi is named once.

    Args:
        fake: A stand-in fake function.
        kodi: Kodi's parameters for it.
        nokwds: Whether Kodi ignores keyword arguments.
        want: The parameters that must be reported, in order.
    """
    assert [param for param, _ in _signature_problems(fake, kodi, nokwds)] == want


def _module_api(module: str) -> dict[str, Any]:
    """Give the data file's entry for one Kodi module.

    Args:
        module: The module name, such as ``"xbmcgui"``.

    Returns:
        Its constants, functions and classes.
    """
    return cast(Dict[str, Any], _API["modules"][module])


def _kind(module: str, name: str) -> str | None:
    """Tell what a module-level name is in Kodi, by the data file.

    Args:
        module: The module name.
        name: The name in the module.

    Returns:
        ``"constants"``, ``"functions"`` or ``"classes"``; ``None`` if the data file lacks it.
    """
    return next((kind for kind in _KINDS if name in _module_api(module)[kind]), None)


def _class_api(module: str, name: str) -> dict[str, Any] | None:
    """Give the data file's entry for a Kodi class.

    Args:
        module: The module name.
        name: The class name.

    Returns:
        The class entry; ``None`` if the data file lacks the class.
    """
    return cast(Optional[Dict[str, Any]], _module_api(module)["classes"].get(name))


def _member_params(module: str, class_name: str, member: str) -> list[str] | None:
    """Give Kodi's parameters of a class's method, looking through its base classes.

    Args:
        module: The module name.
        class_name: The class name.
        member: The method name.

    Returns:
        Its parameters; ``None`` if neither the class nor a base has the method.
    """
    entry = _class_api(module, class_name)
    while entry is not None:
        if member in entry["methods"]:
            return cast(List[str], entry["methods"][member])
        entry = _class_api(module, entry["base"]) if entry["base"] else None
    return None


def _constructor(module: str, class_name: str) -> tuple[list[str] | None, bool]:
    """Give Kodi's constructor parameters of a class.

    Args:
        module: The module name.
        class_name: The class name; the data file must have it.

    Returns:
        The parameters (``None`` if Python cannot construct the class), and whether Kodi
        ignores keyword arguments of the constructor.
    """
    entry = cast(Dict[str, Any], _class_api(module, class_name))
    params = cast(Optional[List[str]], entry["constructor"])
    return params, bool(entry.get("nokwds", False))


def _missing(name: str, where: str) -> str:
    """Explain a name the data file lacks.

    Args:
        name: The name with its module, such as ``xbmcgui.Dialog.yesno``.
        where: Where the name was found.

    Returns:
        The message.
    """
    return (
        f"{where}: {name} is not in {_API_FILE.relative_to(_REPO)}. Check it in the Kodi "
        "20.5-Nexus and 21.3-Omega sources (xbmc/interfaces/legacy/*.h, "
        "xbmc/interfaces/swig/*.i, xbmc/input/actions/ActionIDs.h); add it only if both tags "
        "have it, otherwise stop using it."
    )


def _defined_names(module: str) -> list[str]:
    """List the public module-level names a fake module defines itself (imports excluded).

    Args:
        module: The fake module name.

    Returns:
        The names, in source order.
    """
    tree = ast.parse((_FAKES / f"{module}.py").read_text(encoding="utf-8"))
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names += [target.id for target in targets if isinstance(target, ast.Name)]
    return [name for name in names if not name.startswith("_")]


def _class_members(fake_class: type) -> list[str]:
    """List a fake class's public members, inherited ones included, and a fake ``__init__``.

    Args:
        fake_class: The fake class.

    Returns:
        The member names.
    """
    members = [name for name in dir(fake_class) if not name.startswith("_")]
    if any("__init__" in vars(base) for base in fake_class.__mro__[:-1]):
        members.append("__init__")
    return members


def _fake_cases() -> list[tuple[str, str]]:
    """List every public name of the fakes, class members as ``Class.member``.

    Returns:
        ``(module, name)`` pairs.
    """
    cases: list[tuple[str, str]] = []
    for module in _KODI_MODULES:
        fake = importlib.import_module(module)
        for name in _defined_names(module):
            cases.append((module, name))
            value = getattr(fake, name)
            if inspect.isclass(value):
                cases += [(module, f"{name}.{member}") for member in _class_members(value)]
    return cases


def _param_messages(
    module: str, name: str, function: Callable[..., object], kodi: Sequence[str], nokwds: bool
) -> list[str]:
    """Explain each parameter of a fake callable that Kodi would not accept.

    Args:
        module: The module name.
        name: The callable's name, dotted for a class member.
        function: The fake callable.
        kodi: Kodi's parameters.
        nokwds: Whether Kodi ignores keyword arguments.

    Returns:
        One message per problem.
    """
    problems = _signature_problems(function, kodi, nokwds)
    return [f"{module}.{name}: parameter {param}: {detail}" for param, detail in problems]


def _top_level_problems(module: str, name: str) -> list[str]:
    """Check a fake's module-level name against the data file.

    Args:
        module: The module name.
        name: The name.

    Returns:
        The problems.
    """
    value = getattr(importlib.import_module(module), name)
    fake_kind = "classes" if inspect.isclass(value) else "functions" if callable(value) else None
    kind = _kind(module, name)
    if kind is None:
        return [_missing(f"{module}.{name}", f"tests/fakes/{module}.py")]
    if kind != (fake_kind or "constants"):
        return [f"{module}.{name}: the fake makes it {fake_kind or 'constants'}, Kodi has {kind}"]
    if kind == "functions":
        params = cast(List[str], _module_api(module)["functions"][name]["params"])
        return _param_messages(module, name, value, params, False)
    return []


def _constructor_problems(module: str, class_name: str, fake_class: type) -> list[str]:
    """Check a fake class's ``__init__`` against Kodi's constructor.

    Args:
        module: The module name.
        class_name: The class name; the data file must have it.
        fake_class: The fake class.

    Returns:
        The problems.
    """
    params, nokwds = _constructor(module, class_name)
    if params is not None:
        return _param_messages(module, class_name, fake_class, params, nokwds)
    try:
        fake_class()
    except TypeError:
        return []
    return [f"{module}.{class_name}(): Kodi gives Python no constructor; the fake must raise"]


def _member_problems(module: str, class_name: str, member: str) -> list[str]:
    """Check a fake class member against the data file.

    Args:
        module: The module name.
        class_name: The class name.
        member: The member name, or ``__init__``.

    Returns:
        The problems.
    """
    if _class_api(module, class_name) is None:
        return [_missing(f"{module}.{class_name}", f"tests/fakes/{module}.py")]
    fake_class = getattr(importlib.import_module(module), class_name)
    if member == "__init__":
        return _constructor_problems(module, class_name, fake_class)
    params = _member_params(module, class_name, member)
    if params is None:
        return [_missing(f"{module}.{class_name}.{member}", f"tests/fakes/{module}.py")]
    return _param_messages(
        module, f"{class_name}.{member}", getattr(fake_class, member), params, False
    )


@pytest.mark.parametrize(("module", "name"), _fake_cases())
def test_fake_offers_only_kodi_api_that_kodi_20_and_21_have(module: str, name: str) -> None:
    """Every public fake name, and every parameter, exists in Kodi 20.5 and 21.3.

    A fake name or argument that Kodi lacks lets production code pass Tier 1 and fail on Kodi.

    Args:
        module: The fake module.
        name: The public name, ``Class.member`` for a class member.
    """
    head, _, member = name.partition(".")
    problems = (
        _member_problems(module, head, member) if member else _top_level_problems(module, head)
    )

    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("module", _KODI_MODULES)
def test_fake_instance_attributes_kodi_lacks_are_marked_fake(module: str) -> None:
    """A public attribute a fake sets on ``self`` starts with ``fake_``: Kodi's objects lack it.

    Args:
        module: The fake module.
    """
    tree = ast.parse((_FAKES / f"{module}.py").read_text(encoding="utf-8"))
    unmarked = [
        f"tests/fakes/{module}.py:{node.lineno}: self.{node.attr}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Store)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
        and not node.attr.startswith(("_", "fake_"))
    ]

    assert not unmarked, "name test-only attributes fake_*, or make them private:\n" + "\n".join(
        unmarked
    )


# (file:line, the Kodi name or argument used there, why Kodi does not take it; "" if unlisted)
_Use = Tuple[str, str, str]
_NOKWDS = (
    "Kodi ignores keyword arguments here (python:nokwds, AddonModuleXbmcgui.i): pass it by position"
)
_NO_CONSTRUCTOR = "Python cannot create it in Kodi (non-public constructor)"
_FAKE_ONLY = "a test-only attribute of the fakes; Kodi objects lack it"


class _KodiUses(ast.NodeVisitor):
    """Collects the statically visible uses of Kodi module names in one file that Kodi lacks.

    Seen: attributes of an imported Kodi module (``xbmcgui.X``), ``from xbmcgui import X``,
    keyword arguments of calls to Kodi functions and classes, methods called on a Kodi object
    built in the same expression (``xbmcgui.Dialog().yesno(...)``), and any ``fake_*`` attribute.
    """

    def __init__(self, filename: str) -> None:
        """Start with no imports seen.

        Args:
            filename: The file's path, for the messages.
        """
        self.filename = filename
        self.modules: dict[str, str] = {}
        self.names: dict[str, tuple[str, str]] = {}
        self.problems: list[_Use] = []

    def _report(self, node: ast.expr | ast.stmt, name: str, why: str = "") -> None:
        """Record a use Kodi lacks.

        Args:
            node: Where it is used.
            name: The name or argument.
            why: Why Kodi does not take it; empty if the data file does not list it.
        """
        self.problems.append((f"{self.filename}:{node.lineno}", name, why))

    def visit_Import(self, node: ast.Import) -> None:
        """Remember the local names of imported Kodi modules.

        Args:
            node: The import.
        """
        for alias in node.names:
            if alias.name in _KODI_MODULES:
                self.modules[alias.asname or alias.name] = alias.name

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Check the names imported from a Kodi module and remember them.

        Args:
            node: The import.
        """
        module = node.module or ""
        if module not in _KODI_MODULES:
            return
        for alias in node.names:
            if _kind(module, alias.name) is None:
                self._report(node, f"{module}.{alias.name}")
            self.names[alias.asname or alias.name] = (module, alias.name)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        """Check an attribute of a Kodi module, and flag test-only ``fake_*`` attributes.

        Args:
            node: The attribute access.
        """
        if node.attr.startswith("fake_"):
            self._report(node, node.attr, _FAKE_ONLY)
        elif isinstance(node.value, ast.Name) and node.value.id in self.modules:
            module = self.modules[node.value.id]
            if _kind(module, node.attr) is None:
                self._report(node, f"{module}.{node.attr}")
        self.generic_visit(node)

    def _target(self, func: ast.expr) -> tuple[str, str] | None:
        """Resolve a called expression to a Kodi module-level name.

        Args:
            func: The called expression.

        Returns:
            ``(module, name)``; ``None`` if it is not a Kodi name.
        """
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            module = self.modules.get(func.value.id)
            return None if module is None else (module, func.attr)
        return self.names.get(func.id) if isinstance(func, ast.Name) else None

    def visit_Call(self, node: ast.Call) -> None:
        """Check a call of a Kodi function or class, or of a method on a new Kodi object.

        Args:
            node: The call.
        """
        target = self._target(node.func)
        if target is not None:
            self._check_call(node, *target)
        elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Call):
            owner = self._target(node.func.value.func)
            if owner is not None and _kind(*owner) == "classes":
                self._check_method(node, owner[0], owner[1], node.func.attr)
        self.generic_visit(node)

    def _check_call(self, node: ast.Call, module: str, name: str) -> None:
        """Check the keyword arguments of a call of a Kodi function or class.

        Args:
            node: The call.
            module: The Kodi module.
            name: The function or class name.
        """
        kind = _kind(module, name)
        if kind == "functions":
            params = cast(List[str], _module_api(module)["functions"][name]["params"])
            self._check_keywords(node, f"{module}.{name}", params, False)
        elif kind == "classes":
            constructor, nokwds = _constructor(module, name)
            if constructor is None:
                self._report(node, f"{module}.{name}()", _NO_CONSTRUCTOR)
            else:
                self._check_keywords(node, f"{module}.{name}", constructor, nokwds)

    def _check_method(self, node: ast.Call, module: str, class_name: str, method: str) -> None:
        """Check a method call on a Kodi object and its keyword arguments.

        Args:
            node: The call.
            module: The Kodi module.
            class_name: The object's class.
            method: The method name.
        """
        params = _member_params(module, class_name, method)
        if params is None:
            self._report(node, f"{module}.{class_name}.{method}")
        else:
            self._check_keywords(node, f"{module}.{class_name}.{method}", params, False)

    def _check_keywords(self, node: ast.Call, label: str, params: list[str], nokwds: bool) -> None:
        """Check the keyword arguments of a call against Kodi's parameters.

        Args:
            node: The call.
            label: The callee, for the messages.
            params: Kodi's parameters.
            nokwds: Whether Kodi ignores every keyword argument here.
        """
        names = {param.rstrip("=") for param in params}
        for keyword in node.keywords:
            if keyword.arg is not None and (nokwds or keyword.arg not in names):
                self._report(node, f"{label}({keyword.arg}=)", _NOKWDS if nokwds else "")


def _production_problems(source: str, filename: str) -> list[_Use]:
    """Find uses of Kodi module names and arguments that the data file does not list.

    Args:
        source: Python source code.
        filename: Its path, for the messages.

    Returns:
        One ``(file:line, name, why)`` per use Kodi 20.5 or 21.3 lacks.
    """
    uses = _KodiUses(filename)
    uses.visit(ast.parse(source))
    return uses.problems


@pytest.mark.parametrize(
    ("source", "want"),
    [
        ("import xbmcgui\nx = xbmcgui.REMOTE_0\n", []),
        ("import xbmcgui\nx = xbmcgui.ACTION_REMOTE_0\n", [("f.py:2", "xbmcgui.ACTION_REMOTE_0")]),
        ("from xbmcgui import ACTION_REMOTE_0\n", [("f.py:1", "xbmcgui.ACTION_REMOTE_0")]),
        ("from xbmcgui import REMOTE_0 as zero\n", []),
        ("import xbmcgui as gui\n\n\ngui.Bogus\n", [("f.py:4", "xbmcgui.Bogus")]),
        ("import xbmcplugin\nxbmcplugin.endOfDirectory(1, succeeded=True)\n", []),
        (
            "import xbmcplugin\nxbmcplugin.endOfDirectory(1, success=True)\n",
            [("f.py:2", "xbmcplugin.endOfDirectory(success=)")],
        ),
        (
            "import xbmcgui\nxbmcgui.ListItem(label='a', thumb='t')\n",
            [("f.py:2", "xbmcgui.ListItem(thumb=)")],
        ),
        (
            "from xbmcgui import ListItem\nListItem(thumb='t')\n",
            [("f.py:2", "xbmcgui.ListItem(thumb=)")],
        ),
        ("import xbmcgui\nxbmcgui.ListItem(**options)\n", []),
        (
            "import xbmcgui\nxbmcgui.Window(existingWindowId=10000)\n",
            [("f.py:2", "xbmcgui.Window(existingWindowId=)")],
        ),
        ("import xbmcgui\nxbmcgui.Control()\n", [("f.py:2", "xbmcgui.Control()")]),
        (
            "import xbmcgui\nxbmcgui.Dialog().yesnoo('a', 'b')\n",
            [("f.py:2", "xbmcgui.Dialog.yesnoo")],
        ),
        (
            "import xbmcgui\nxbmcgui.Dialog().yesno('a', 'b', autoclse=1)\n",
            [("f.py:2", "xbmcgui.Dialog.yesno(autoclse=)")],
        ),
        ("import xbmcgui\nxbmcgui.WindowXMLDialog('a.xml', '/p').getProperty('k')\n", []),
        ("label = control.fake_image\n", [("f.py:1", "fake_image")]),
        ("import os\nos.ACTION_REMOTE_0\n", []),
    ],
    ids=[
        "known-constant",
        "unknown-constant",
        "unknown-from-import",
        "known-from-import-alias",
        "unknown-through-module-alias",
        "known-keyword",
        "unknown-function-keyword",
        "unknown-constructor-keyword",
        "unknown-keyword-of-from-imported-class",
        "keyword-mapping-not-statically-visible",
        "keyword-kodi-ignores",
        "class-python-cannot-construct",
        "unknown-method-of-new-object",
        "unknown-method-keyword",
        "inherited-method",
        "fake-only-attribute",
        "other-module",
    ],
)
def test_production_problems_locate_each_use_kodi_lacks(
    source: str, want: list[tuple[str, str]]
) -> None:
    """Each use of a Kodi name or keyword argument that Kodi lacks is reported at its line.

    Args:
        source: Code using the Kodi modules.
        want: The ``(file:line, name)`` uses that must be reported.
    """
    uses = _production_problems(source, "f.py")

    assert [(where, name) for where, name, _ in uses] == want


_ENTRY_SCRIPTS = ("default.py", "service.py", "context_library.py", "context_slideshow.py")
_PRODUCTION = sorted((_REPO / "resources").rglob("*.py")) + [
    _REPO / name for name in _ENTRY_SCRIPTS
]


def test_production_uses_only_kodi_api_that_kodi_20_and_21_have() -> None:
    """Every Kodi name and keyword argument the addon uses exists in Kodi 20.5 and 21.3.

    The fakes cannot catch a name both they and production get wrong (``ACTION_REMOTE_0``).
    """
    problems = []
    for path in _PRODUCTION:
        filename = path.relative_to(_REPO).as_posix()
        uses = _production_problems(path.read_text(encoding="utf-8"), filename)
        problems += [f"{w}: {name}: {why}" if why else _missing(name, w) for w, name, why in uses]

    assert _PRODUCTION and not problems, "\n".join(problems)
