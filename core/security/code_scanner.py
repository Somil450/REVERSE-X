"""Static AST safety scanner for synthesized application code."""

import ast
from pathlib import Path

_FORBIDDEN_CALLS = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "system",
    "popen",
}

_FORBIDDEN_IMPORTS = {
    "subprocess",
    "pty",
    "ctypes",
}


class StaticCodeScanResult:
    """Result of scanning synthesized Python files for unsafe constructs."""

    def __init__(self, passed: bool, violations: list[str]) -> None:
        self.passed = passed
        self.violations = violations


def scan_python_source(source: str, *, filename: str = "<generated>") -> StaticCodeScanResult:
    """Parse Python code via AST and reject forbidden dynamic execution or host-escape calls."""
    violations: list[str] = []
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return StaticCodeScanResult(False, [f"{filename}:{exc.lineno}: SyntaxError: {exc.msg}"])

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in _FORBIDDEN_IMPORTS:
                    violations.append(f"{filename}:{node.lineno}: Forbidden import '{alias.name}'")
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            if root in _FORBIDDEN_IMPORTS:
                violations.append(f"{filename}:{node.lineno}: Forbidden import '{node.module}'")
        elif isinstance(node, ast.Call):
            fn = node.func
            name = (
                fn.id
                if isinstance(fn, ast.Name)
                else (fn.attr if isinstance(fn, ast.Attribute) else "")
            )
            if name in _FORBIDDEN_CALLS:
                violations.append(f"{filename}:{node.lineno}: Forbidden call '{name}()'")

    return StaticCodeScanResult(len(violations) == 0, violations)


def scan_directory(directory: Path) -> StaticCodeScanResult:
    """Scan all Python files under `directory`."""
    all_violations: list[str] = []
    for py_file in sorted(directory.rglob("*.py")):
        res = scan_python_source(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        all_violations.extend(res.violations)
    return StaticCodeScanResult(len(all_violations) == 0, all_violations)
