#!/usr/bin/env python3
"""Make Django-generated squash candidates importable and remove dead model DDL."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "squash-preview"
REFERENCE = re.compile(
    r"(?P<module>(?:accounts|fleet|organizations)\.migrations\.\d{4}_[A-Za-z0-9_]+)\.(?P<callable>[A-Za-z_][A-Za-z0-9_]*)"
)


def remove_operation(source: str, operation: str, model_name: str) -> str:
    pattern = re.compile(
        rf"(?m)^        migrations\.{operation}\(\n"
        rf"(?:(?!^        \),).)*?name=['\"]{re.escape(model_name)}['\"]"
        rf"(?:(?!^        \),).)*?^        \),\n",
        re.DOTALL,
    )
    updated, count = pattern.subn("", source)
    if count != 1:
        raise RuntimeError(
            f"Expected exactly one {operation} for {model_name}; found {count}"
        )
    return updated


def main() -> None:
    for path in sorted(ROOT.glob("*/*.py")):
        source = path.read_text(encoding="utf-8")
        modules = sorted(set(REFERENCE.findall(source)))
        module_names = sorted(
            set(re.findall(
                r"((?:accounts|fleet|organizations)\.migrations\.\d{4}_[A-Za-z0-9_]+)",
                source,
            ))
        )
        aliases = {
            module: f"_squash_source_{index}"
            for index, module in enumerate(module_names, start=1)
        }
        for module, alias in aliases.items():
            source = source.replace(
                module + ".",
                alias + ".",
            )
        if aliases:
            imports = [
                "import importlib as _squash_importlib",
                *[
                    f"{alias} = _squash_importlib.import_module({module!r})"
                    for module, alias in aliases.items()
                ],
                "",
            ]
            source = "\n".join(imports) + source

        if path.parent.name == "accounts":
            source = remove_operation(source, "CreateModel", "NotificationReadState")
            source = remove_operation(source, "DeleteModel", "NotificationReadState")

        ast.parse(source, filename=str(path))
        path.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    main()
