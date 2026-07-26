"""Deterministic Python, FastAPI, and Pytest detector rules."""

from __future__ import annotations

import ast
import re
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from app.domain.ledger import EvidenceCandidate
from app.domain.policy import DETECTOR_VERSION

_ROUTE_METHODS = frozenset(
    {"delete", "get", "head", "options", "patch", "post", "put", "trace", "websocket"}
)
_DOCUMENTATION_SKILLS = ("fastapi", "pytest", "python")
_MAX_EXCERPT_CHARACTERS = 2_000
_MAX_EVIDENCE_PER_RULE_PER_FILE = 20
_FASTAPI_CONSTRUCTOR_PATHS = frozenset(
    {
        "fastapi.APIRouter",
        "fastapi.FastAPI",
        "fastapi.applications.FastAPI",
        "fastapi.routing.APIRouter",
    }
)


@dataclass(frozen=True, slots=True)
class DetectorFile:
    path: str
    purpose: str
    content_hash: str
    text: str
    redacted_text: str


@dataclass(frozen=True, slots=True)
class DetectionResult:
    evidence: tuple[EvidenceCandidate, ...]
    python_ast_parse_failure_paths: tuple[str, ...]
    manifest_parse_failure_paths: tuple[str, ...]


def _excerpt(lines: list[str], start_line: int, end_line: int) -> str:
    excerpt = "\n".join(lines[start_line - 1 : end_line])
    if len(excerpt) > _MAX_EXCERPT_CHARACTERS:
        return excerpt[: _MAX_EXCERPT_CHARACTERS - 1] + "…"
    return excerpt


def _candidate(
    source: DetectorFile,
    lines: list[str],
    *,
    skill: str,
    rule: str,
    kind: str,
    confidence: str,
    start_line: int,
    end_line: int,
) -> EvidenceCandidate | None:
    excerpt = _excerpt(lines, start_line, end_line)
    if not excerpt:
        return None
    return EvidenceCandidate(
        file_path=source.path,
        canonical_skill_id=skill,
        rule_id=rule,
        detector_version=DETECTOR_VERSION,
        evidence_kind=kind,
        confidence=confidence,
        start_line=start_line,
        end_line=end_line,
        source_content_hash=source.content_hash,
        redacted_excerpt=excerpt,
    )


def _imported_modules(node: ast.Import | ast.ImportFrom) -> set[str]:
    if isinstance(node, ast.ImportFrom):
        return {node.module.split(".", 1)[0]} if node.module else set()
    return {alias.name.split(".", 1)[0] for alias in node.names}


def _route_decorator_line(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    fastapi_receivers: set[str],
) -> int | None:
    for decorator in node.decorator_list:
        call = decorator if isinstance(decorator, ast.Call) else None
        target = call.func if call is not None else decorator
        if (
            isinstance(target, ast.Attribute)
            and target.attr.casefold() in _ROUTE_METHODS
            and isinstance(target.value, ast.Name)
            and target.value.id in fastapi_receivers
        ):
            return getattr(decorator, "lineno", None)
    return None


def _dotted_name(node: ast.expr) -> str | None:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))


def _is_fastapi_constructor_call(
    value: ast.expr | None,
    *,
    constructor_aliases: dict[str, str],
    module_aliases: dict[str, str],
) -> bool:
    if not isinstance(value, ast.Call):
        return False
    dotted = _dotted_name(value.func)
    if dotted is None:
        return False
    if "." not in dotted:
        return dotted in constructor_aliases
    root, suffix = dotted.split(".", 1)
    module = module_aliases.get(root)
    return module is not None and f"{module}.{suffix}" in _FASTAPI_CONSTRUCTOR_PATHS


def _assignment_names(node: ast.Assign | ast.AnnAssign) -> set[str]:
    if isinstance(node, ast.AnnAssign):
        return {node.target.id} if isinstance(node.target, ast.Name) else set()
    return {target.id for target in node.targets if isinstance(target, ast.Name)}


def _fastapi_route_lines(
    tree: ast.Module,
) -> dict[int, int]:
    """Return route function lines keyed by decorator line.

    Only direct module-level assignments from recognized FastAPI constructors are
    followed. This intentionally favors false negatives over treating an arbitrary
    object with a ``get``/``post`` method as framework evidence.
    """

    constructor_aliases: dict[str, str] = {}
    module_aliases: dict[str, str] = {}
    receivers: set[str] = set()
    route_lines: dict[int, int] = {}

    for statement in tree.body:
        if isinstance(statement, ast.Import):
            for alias in statement.names:
                local_name = alias.asname or alias.name.split(".", 1)[0]
                constructor_aliases.pop(local_name, None)
                module_aliases.pop(local_name, None)
                receivers.discard(local_name)
                if alias.name != "fastapi" and not alias.name.startswith("fastapi."):
                    continue
                module_aliases[local_name] = alias.name if alias.asname else "fastapi"
            continue

        if isinstance(statement, ast.ImportFrom):
            module = statement.module
            for alias in statement.names:
                if alias.name == "*":
                    continue
                local_name = alias.asname or alias.name
                constructor_aliases.pop(local_name, None)
                module_aliases.pop(local_name, None)
                receivers.discard(local_name)
                if module != "fastapi" and not (
                    module and module.startswith("fastapi.")
                ):
                    continue
                imported_path = f"{module}.{alias.name}"
                if imported_path in _FASTAPI_CONSTRUCTOR_PATHS:
                    constructor_aliases[local_name] = imported_path
                elif imported_path in {"fastapi.applications", "fastapi.routing"}:
                    module_aliases[local_name] = imported_path
            continue

        if isinstance(statement, (ast.Assign, ast.AnnAssign)):
            names = _assignment_names(statement)
            value = statement.value
            if _is_fastapi_constructor_call(
                value,
                constructor_aliases=constructor_aliases,
                module_aliases=module_aliases,
            ):
                receivers.update(names)
            else:
                receivers.difference_update(names)
            for name in names:
                constructor_aliases.pop(name, None)
                module_aliases.pop(name, None)
            continue

        if isinstance(statement, ast.AugAssign) and isinstance(statement.target, ast.Name):
            receivers.discard(statement.target.id)
            constructor_aliases.pop(statement.target.id, None)
            module_aliases.pop(statement.target.id, None)
            continue

        if isinstance(statement, ast.Delete):
            for target in statement.targets:
                if not isinstance(target, ast.Name):
                    continue
                receivers.discard(target.id)
                constructor_aliases.pop(target.id, None)
                module_aliases.pop(target.id, None)
            continue

        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decorator_line = _route_decorator_line(statement, receivers)
            if decorator_line is not None:
                route_lines[decorator_line] = statement.lineno
            receivers.discard(statement.name)
            constructor_aliases.pop(statement.name, None)
            module_aliases.pop(statement.name, None)
            continue

        if isinstance(statement, ast.ClassDef):
            receivers.discard(statement.name)
            constructor_aliases.pop(statement.name, None)
            module_aliases.pop(statement.name, None)

    return route_lines


def _toml_string_tokens(fragment: str) -> tuple[list[str], int] | None:
    """Return decoded one-line TOML strings and the array-bracket delta."""

    values: list[str] = []
    bracket_delta = 0
    index = 0
    while index < len(fragment):
        character = fragment[index]
        if character == "#":
            break
        if character == "[":
            bracket_delta += 1
            index += 1
            continue
        if character == "]":
            bracket_delta -= 1
            index += 1
            continue
        if character not in {"'", '"'}:
            index += 1
            continue
        quote_character = character
        if fragment[index : index + 3] == quote_character * 3:
            return None
        start = index
        index += 1
        escaped = False
        while index < len(fragment):
            current = fragment[index]
            if quote_character == '"' and current == "\\" and not escaped:
                escaped = True
                index += 1
                continue
            if current == quote_character and not escaped:
                index += 1
                break
            escaped = False
            index += 1
        else:
            return None
        token = fragment[start:index]
        try:
            decoded = tomllib.loads(f"value = {token}")["value"]
        except (KeyError, tomllib.TOMLDecodeError, ValueError):
            return None
        if not isinstance(decoded, str):
            return None
        values.append(decoded)
    return values, bracket_delta


def _toml_dependency_lines(text: str) -> dict[str, list[int]] | None:
    """Locate only strings structurally inside PEP 621 dependency arrays."""

    locations: dict[str, list[int]] = defaultdict(list)
    table: str | None = None
    collecting = False
    bracket_depth = 0
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not collecting:
            if not stripped or stripped.startswith("#"):
                continue
            table_match = re.fullmatch(r"\[([^\[\]]+)\]\s*(?:#.*)?", stripped)
            if table_match:
                table = table_match.group(1).strip()
                continue
            assignment: re.Match[str] | None = None
            if table == "project":
                assignment = re.match(r"^\s*dependencies\s*=\s*(.*)$", line)
            elif table == "project.optional-dependencies":
                assignment = re.match(r"^\s*(?:[^=]+?)\s*=\s*(.*)$", line)
            if assignment is None:
                continue
            fragment = assignment.group(1)
            if not fragment.lstrip().startswith("["):
                return None
            collecting = True
        else:
            fragment = line

        parsed = _toml_string_tokens(fragment)
        if parsed is None:
            return None
        values, delta = parsed
        bracket_depth += delta
        if bracket_depth < 0:
            return None
        for value in values:
            locations[value].append(line_number)
        if collecting and bracket_depth == 0:
            collecting = False
    if collecting or bracket_depth != 0:
        return None
    return dict(locations)


def _parsed_requirement(value: str) -> str | None:
    try:
        return canonicalize_name(Requirement(value).name)
    except InvalidRequirement:
        return None


def _manifest_dependencies(
    source: DetectorFile,
) -> tuple[dict[str, list[int]], bool]:
    name = PurePosixPath(source.path).name.casefold()
    if name == "pyproject.toml":
        try:
            data = tomllib.loads(source.text)
        except (tomllib.TOMLDecodeError, ValueError):
            return {}, True
        dependencies: list[object] = []
        project = data.get("project")
        if project is None:
            tool = data.get("tool")
            poetry = tool.get("poetry") if isinstance(tool, dict) else None
            if isinstance(poetry, dict) and "dependencies" in poetry:
                return {}, True
            return {}, False
        if not isinstance(project, dict):
            return {}, True
        project_dependencies = project.get("dependencies", [])
        if not isinstance(project_dependencies, list):
            return {}, True
        dependencies.extend(project_dependencies)
        optional = project.get("optional-dependencies", {})
        if not isinstance(optional, dict):
            return {}, True
        for group in optional.values():
            if not isinstance(group, list):
                return {}, True
            dependencies.extend(group)

        source_lines = _toml_dependency_lines(source.text)
        if source_lines is None:
            return {}, True
        parsed_dependencies: dict[str, list[int]] = defaultdict(list)
        for value in dependencies:
            if not isinstance(value, str):
                return {}, True
            normalized = _parsed_requirement(value)
            locations = source_lines.get(value)
            if normalized is None or not locations:
                return {}, True
            parsed_dependencies[normalized].append(locations.pop(0))
        if any(source_lines.values()):
            return {}, True
        return dict(parsed_dependencies), False
    if name.startswith("requirements") and name.endswith(".txt"):
        requirement_dependencies: dict[str, list[int]] = defaultdict(list)
        for line_number, line in enumerate(source.text.splitlines(), start=1):
            candidate = line.strip()
            if not candidate or candidate.startswith("#"):
                continue
            candidate = re.sub(r"\s+#.*$", "", candidate).strip()
            normalized = _parsed_requirement(candidate)
            if normalized is None:
                return {}, True
            requirement_dependencies[normalized].append(line_number)
        return dict(requirement_dependencies), False
    return {}, True


class PythonEvidenceDetector:
    """Produce stable evidence candidates without importing repository modules."""

    def detect(self, files: list[DetectorFile]) -> list[EvidenceCandidate]:
        return list(self.detect_with_diagnostics(files).evidence)

    def detect_with_diagnostics(self, files: list[DetectorFile]) -> DetectionResult:
        evidence: list[EvidenceCandidate] = []
        parse_failure_paths: list[str] = []
        manifest_parse_failure_paths: list[str] = []
        for source in sorted(files, key=lambda item: item.path):
            candidates: list[EvidenceCandidate]
            if source.purpose == "manifest":
                candidates, parse_failed = self._detect_manifest(source)
                if parse_failed:
                    manifest_parse_failure_paths.append(source.path)
            elif source.path.casefold().endswith(".py"):
                python_candidates = self._detect_python(source)
                if python_candidates is None:
                    parse_failure_paths.append(source.path)
                    candidates = []
                else:
                    candidates = python_candidates
            elif source.purpose == "documentation":
                candidates = self._detect_documentation(source)
            else:
                candidates = []
            evidence.extend(self._bounded_file_candidates(candidates))
        ordered_evidence = tuple(
            sorted(
                evidence,
                key=lambda item: (
                    item.canonical_skill_id,
                    item.file_path,
                    item.start_line,
                    item.rule_id,
                    item.end_line,
                ),
            )
        )
        return DetectionResult(
            evidence=ordered_evidence,
            python_ast_parse_failure_paths=tuple(parse_failure_paths),
            manifest_parse_failure_paths=tuple(manifest_parse_failure_paths),
        )

    @staticmethod
    def _bounded_file_candidates(
        candidates: list[EvidenceCandidate],
    ) -> list[EvidenceCandidate]:
        """Retain deterministic representative evidence for each rule in a file."""

        counts: dict[str, int] = {}
        bounded: list[EvidenceCandidate] = []
        for candidate in sorted(
            candidates,
            key=lambda item: (
                item.start_line,
                item.rule_id,
                item.end_line,
                item.canonical_skill_id,
            ),
        ):
            count = counts.get(candidate.rule_id, 0)
            if count >= _MAX_EVIDENCE_PER_RULE_PER_FILE:
                continue
            counts[candidate.rule_id] = count + 1
            bounded.append(candidate)
        return bounded

    def _detect_manifest(
        self, source: DetectorFile
    ) -> tuple[list[EvidenceCandidate], bool]:
        dependencies, parse_failed = _manifest_dependencies(source)
        redacted_lines = source.redacted_text.splitlines()
        candidates: list[EvidenceCandidate] = []
        for skill in ("fastapi", "pytest"):
            dependency_lines = dependencies.get(skill)
            if not dependency_lines:
                continue
            line_number = min(dependency_lines)
            candidate = _candidate(
                source,
                redacted_lines,
                skill=skill,
                rule=f"{skill}.manifest_dependency",
                kind="manifest_dependency",
                confidence="high",
                start_line=line_number,
                end_line=line_number,
            )
            if candidate:
                candidates.append(candidate)
        return candidates, parse_failed

    def _detect_python(
        self, source: DetectorFile
    ) -> list[EvidenceCandidate] | None:
        try:
            tree = ast.parse(source.text, filename=source.path)
        except (SyntaxError, ValueError, MemoryError, RecursionError):
            return None

        redacted_lines = source.redacted_text.splitlines()
        candidates: list[EvidenceCandidate] = []
        imports = [
            node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
        ]
        imports.sort(key=lambda node: (node.lineno, node.col_offset))
        is_test_file = source.purpose == "test"

        if imports and not is_test_file:
            first_import = imports[0]
            candidate = _candidate(
                source,
                redacted_lines,
                skill="python",
                rule="python.import",
                kind="import",
                confidence="high",
                start_line=first_import.lineno,
                end_line=getattr(first_import, "end_lineno", first_import.lineno)
                or first_import.lineno,
            )
            if candidate:
                candidates.append(candidate)

        fastapi_imports = [
            node for node in imports if "fastapi" in _imported_modules(node)
        ]
        if fastapi_imports and not is_test_file:
            first_fastapi_import = fastapi_imports[0]
            candidate = _candidate(
                source,
                redacted_lines,
                skill="fastapi",
                rule="fastapi.import",
                kind="import",
                confidence="high",
                start_line=first_fastapi_import.lineno,
                end_line=getattr(
                    first_fastapi_import, "end_lineno", first_fastapi_import.lineno
                )
                or first_fastapi_import.lineno,
            )
            if candidate:
                candidates.append(candidate)

        if fastapi_imports:
            for decorator_line, function_line in sorted(_fastapi_route_lines(tree).items()):
                candidate = _candidate(
                    source,
                    redacted_lines,
                    skill="fastapi",
                    rule="fastapi.route_decorator",
                    kind="route",
                    confidence="high",
                    start_line=decorator_line,
                    end_line=function_line,
                )
                if candidate:
                    candidates.append(candidate)

        if is_test_file:
            tests = [
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test_")
            ]
            tests.sort(key=lambda node: (node.lineno, node.col_offset))
            for function in tests:
                end_line = min(
                    getattr(function, "end_lineno", function.lineno) or function.lineno,
                    function.lineno + 11,
                )
                candidate = _candidate(
                    source,
                    redacted_lines,
                    skill="pytest",
                    rule="pytest.test_function",
                    kind="test",
                    confidence="high",
                    start_line=function.lineno,
                    end_line=end_line,
                )
                if candidate:
                    candidates.append(candidate)

        top_level_assignments = [
            node for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))
        ]
        redacted_assignments = [
            node
            for node in top_level_assignments
            if "[REDACTED:" in _excerpt(
                redacted_lines,
                node.lineno,
                getattr(node, "end_lineno", node.lineno) or node.lineno,
            )
        ]
        if redacted_assignments:
            start_line = min(node.lineno for node in redacted_assignments)
            end_line = max(
                getattr(node, "end_lineno", node.lineno) or node.lineno
                for node in redacted_assignments
            )
            candidate = _candidate(
                source,
                redacted_lines,
                skill="python",
                rule="python.module_assignment",
                kind="language_syntax",
                confidence="high",
                start_line=start_line,
                end_line=end_line,
            )
            if candidate:
                candidates.append(candidate)

        if not imports and not redacted_assignments and not is_test_file:
            typed_functions = [
                node
                for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and (
                    node.returns is not None
                    or any(argument.annotation is not None for argument in node.args.args)
                )
            ]
            if typed_functions:
                function = typed_functions[0]
                end_line = min(
                    getattr(function, "end_lineno", function.lineno) or function.lineno,
                    function.lineno + 7,
                )
                candidate = _candidate(
                    source,
                    redacted_lines,
                    skill="python",
                    rule="python.typed_function",
                    kind="language_syntax",
                    confidence="high",
                    start_line=function.lineno,
                    end_line=end_line,
                )
                if candidate:
                    candidates.append(candidate)
        return candidates

    def _detect_documentation(self, source: DetectorFile) -> list[EvidenceCandidate]:
        candidates: list[EvidenceCandidate] = []
        lines = source.text.splitlines()
        redacted_lines = source.redacted_text.splitlines()
        for skill in _DOCUMENTATION_SKILLS:
            pattern = re.compile(rf"(?i)\b{skill}\b")
            matching_lines = [
                index
                for index, line in enumerate(lines, start=1)
                if pattern.search(line)
            ]
            line_number = next(
                (
                    index
                    for index in matching_lines
                    if not lines[index - 1].lstrip().startswith("#")
                ),
                matching_lines[0] if matching_lines else None,
            )
            if line_number is None:
                continue
            candidate = _candidate(
                source,
                redacted_lines,
                skill=skill,
                rule=f"{skill}.documentation_reference",
                kind="documentation_reference",
                confidence="low",
                start_line=line_number,
                end_line=line_number,
            )
            if candidate:
                candidates.append(candidate)
        return candidates
