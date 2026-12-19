"""Static, syntax-based extraction. Unsupported formats remain searchable as text."""

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import tree_sitter_javascript as javascript
import tree_sitter_python as python
import tree_sitter_typescript as typescript
from tree_sitter import Language, Node, Parser

GRAMMARS = {
    "Python": Language(python.language()),
    "JavaScript": Language(javascript.language()),
    "TypeScript": Language(typescript.language_typescript()),
    "TSX": Language(typescript.language_tsx()),
}
DECLARATIONS = {
    "function_definition": "function",
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "method_definition": "method",
    "class_definition": "class",
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
}
VERBS = {"get", "post", "put", "patch", "delete", "options", "head", "all"}


@dataclass
class Definition:
    name: str
    kind: str
    start_line: int
    end_line: int
    parent: str | None = None
    calls: list[str] = field(default_factory=list)
    model: bool = False
    relationships: list[str] = field(default_factory=list)


@dataclass
class Route:
    method: str
    path: str
    handler: str
    line: int


@dataclass
class Parsed:
    symbols: list[Definition] = field(default_factory=list)
    imports: set[str] = field(default_factory=set)
    endpoints: list[Route] = field(default_factory=list)
    comments: list[tuple[int, int]] = field(default_factory=list)
    syntax_errors: bool = False


def _text(node: Node | None, limit: int = 512) -> str:
    if node is None or node.end_byte - node.start_byte > limit:
        return ""
    return node.text.decode("utf8")


def _literal(node: Node | None) -> str | None:
    """Only simple literals. Dynamic strings can't provide reliable routes/imports."""
    if node is None or node.type not in ("string", "template_string"):
        return None
    value = _text(node, 1024)
    if (
        len(value) >= 2
        and value[0] in ("'", '"', chr(96))
        and value[-1] == value[0]
        and "$" + "{" not in value
        and "\\" not in value
    ):
        return value[1:-1]
    return None


def _python_import(node: Node, parsed: Parsed):
    module = _text(node.child_by_field_name("module_name"))
    if module.strip("."):
        parsed.imports.add(module)
        return
    for name in node.children_by_field_name("name"):
        if name.type == "aliased_import":
            name = name.child_by_field_name("name")
        if text := _text(name):
            parsed.imports.add(module + text)


def _declaration(node: Node, owner: Definition | None):
    kind = DECLARATIONS.get(node.type)
    name = node.child_by_field_name("name")
    if node.type in (
        "variable_declarator",
        "public_field_definition",
        "pair",
        "field_definition",
        "assignment_expression",
    ):
        name = name or node.child_by_field_name("property") or node.child_by_field_name("key")
        name = name or node.child_by_field_name("left")
        value = node.child_by_field_name("value") or node.child_by_field_name("right")
        if value and value.type in (
            "arrow_function",
            "function_expression",
            "generator_function",
        ):
            kind = "function"
        elif value and value.type == "class":
            kind = "class"
    if not kind or not _text(name):
        return None
    if owner and owner.kind == "class" and kind == "function":
        kind = "method"
    outer = node
    while outer.parent and outer.parent.type in (
        "decorated_definition",
        "export_statement",
        "lexical_declaration",
        "variable_declaration",
    ):
        outer = outer.parent
    return Definition(
        _text(name),
        kind,
        outer.start_point.row + 1,
        outer.end_point.row + 1,
        owner.name if owner else None,
    )


def _route(node: Node, callee: str, args: list[Node], is_python: bool, parsed: Parsed):
    if not args:
        return
    path_arg = args[0]
    if is_python and path_arg.type == "keyword_argument":
        path_arg = next(
            (
                arg.child_by_field_name("value")
                for arg in args
                if arg.type == "keyword_argument"
                and _text(arg.child_by_field_name("name")) in {"path", "rule"}
            ),
            None,
        )
    path = _literal(path_arg)
    if path is None or not path.startswith("/"):
        return
    receiver, _, verb = callee.rpartition(".")
    line = node.start_point.row + 1
    if is_python and node.parent.type == "decorator" and node.parent.parent:
        definition = node.parent.parent.child_by_field_name("definition")
        if not definition:
            return
        handler = _text(definition.child_by_field_name("name"))
        if verb in ("route", "api_route"):
            methods = None
            for arg in args:
                if (
                    arg.type == "keyword_argument"
                    and _text(arg.child_by_field_name("name")) == "methods"
                ):
                    methods = arg.child_by_field_name("value")
            if methods and methods.type in ("list", "tuple", "set"):
                for child in methods.named_children:
                    value = _literal(child)
                    if value and value.lower() in VERBS:
                        parsed.endpoints.append(Route(value.upper(), path, handler, line))
                return
            verb = "route"  # decorators with unknown defaults
        elif verb not in VERBS:
            return
    elif (
        not is_python
        and receiver.rsplit(".", 1)[-1].lower() in {"app", "router", "server", "fastify"}
        and verb in VERBS
        and len(args) >= 2
        and args[-1].type
        in {"identifier", "member_expression", "arrow_function", "function_expression"}
    ):
        handler = (
            _text(args[-1]) if args[-1].type in ("identifier", "member_expression") else "inline"
        )
    else:
        return
    parsed.endpoints.append(Route(verb.upper(), path, handler, line))


def _call(node: Node, owner: Definition | None, parsed: Parsed, is_python: bool):
    callee = _text(node.child_by_field_name("function") or node.child_by_field_name("constructor"))
    if not callee:
        return
    if (
        owner
        and len(owner.calls) < 256
        and re.fullmatch(r"[\w$.]+", callee)
        and callee not in owner.calls
    ):
        owner.calls.append(callee)
    args = node.child_by_field_name("arguments")
    children = args.named_children if args else []
    if owner and owner.kind == "class":
        name = callee.rsplit(".", 1)[-1]
        if name in (
            "Column",
            "mapped_column",
            "ForeignKey",
            "relationship",
            "ManyToManyField",
            "OneToOneField",
        ):
            owner.model = True
            if name not in ("Column", "mapped_column") and children:
                target = _literal(children[0])
                if children[0].type in ("identifier", "attribute"):
                    target = _text(children[0])
                if target and len(owner.relationships) < 100:
                    owner.relationships.append(target)
    if not is_python and callee in ("require", "import") and children:
        if source := _literal(children[0]):
            parsed.imports.add(source)
    elif "." in callee:
        _route(node, callee, children, is_python, parsed)


def parse(path: str, language: str, content: str) -> Parsed:
    result = Parsed()
    grammar = GRAMMARS.get("TSX" if PurePosixPath(path).suffix.lower() == ".tsx" else language)
    if not grammar:
        return result
    root = Parser(grammar).parse(content.encode()).root_node
    result.syntax_errors = root.has_error
    is_python = language == "Python"
    # Explicit stack keeps deeply nested source independent of Python's recursion limit.
    stack = [(root, None)]
    while stack:
        node, owner = stack.pop()
        if node.type == "comment" or (
            is_python and node.type == "string" and node.parent.type == "expression_statement"
        ):
            result.comments.append((node.start_point.row + 1, node.end_point.row + 1))
        elif is_python and node.type in ("import_statement", "import_from_statement"):
            _python_import(node, result)
        elif node.type in ("import_statement", "export_statement"):
            if spec := _literal(node.child_by_field_name("source")):
                result.imports.add(spec)
        elif node.type in ("call", "call_expression", "new_expression"):
            _call(node, owner, result, is_python)
        elif declaration := _declaration(node, owner):
            if declaration.kind == "class":
                bases = node.child_by_field_name("superclasses")
                if not bases:
                    bases = next(
                        (c for c in node.named_children if c.type == "class_heritage"),
                        None,
                    )
                declaration.model = bool(
                    re.search(r"\b(?:Model|SQLModel|DeclarativeBase)\b", _text(bases))
                )
            result.symbols.append(declaration)
            owner = declaration
        stack.extend((child, owner) for child in reversed(node.named_children))
    return result
