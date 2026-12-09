#!/usr/bin/env python3
"""Make Django squash candidates self-contained and eliminate dead model DDL.

Django's squashmigrations command can retain imports of historical migration
modules for RunPython callables.  Those imports make a supposedly consolidated
migration depend on the very files it is intended to replace.  This script
copies the referenced migration support code into the candidate, then removes
CreateModel/DeleteModel pairs that have no intervening use.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOT = REPO_ROOT / "squash-preview"
BACKEND = REPO_ROOT / "sana-backend"
MODULE_PATTERN = re.compile(
    r"(?P<module>(?:accounts|fleet|organizations)\.migrations\.\d{4}_[A-Za-z0-9_]+)"
    r"\.(?P<callable>[A-Za-z_][A-Za-z0-9_]*)"
)
MODULE_NAME_PATTERN = re.compile(
    r"((?:accounts|fleet|organizations)\.migrations\.\d{4}_[A-Za-z0-9_]+)"
)


class RenameNames(ast.NodeTransformer):
    def __init__(self, names: dict[str, str]) -> None:
        self.names = names

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if node.id in self.names:
            node.id = self.names[node.id]
        return node


def inline_historical_callables(source: str, candidate: Path) -> str:
    # Remove Django's generated reminder block; it lists historical modules in
    # comments even after the corresponding data operations have been pruned.
    source = re.sub(
        r"(?m)^# Functions from the following migrations need manual copying\.\n"
        r"(?:^#.*\n)*",
        "",
        source,
    )
    module_names = sorted(set(MODULE_NAME_PATTERN.findall(source)))
    if not module_names:
        return source

    inserted_imports: list[str] = []
    inserted_nodes: list[str] = []
    module_callable_names: dict[tuple[str, str], str] = {}
    seen_imports: set[str] = set()
    imported_aliases: dict[str, tuple[str, str]] = {}

    for module_name in module_names:
        relative = Path(*module_name.split(".")).with_suffix(".py")
        migration_path = BACKEND / relative
        if not migration_path.is_file():
            raise RuntimeError(
                f"{candidate.name}: referenced historical migration is missing: "
                f"{migration_path}"
            )

        tree = ast.parse(migration_path.read_text(encoding="utf-8"), filename=str(migration_path))
        module_prefix = "_squashed_" + module_name.rsplit(".", 1)[-1]
        rename_map: dict[str, str] = {}

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name != "Migration":
                rename_map[node.name] = f"{module_prefix}_{node.name}"
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        rename_map[target.id] = f"{module_prefix}_{target.id}"

        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                rendered = ast.unparse(node)
                aliases = node.names
                for item in aliases:
                    bound_name = item.asname or (
                        item.name.split(".")[0] if isinstance(node, ast.Import) else item.name
                    )
                    previous = imported_aliases.get(bound_name)
                    if isinstance(node, ast.Import) and item.asname is None:
                        import_root = f"import:{item.name.split('.')[0]}"
                    elif isinstance(node, ast.ImportFrom):
                        import_root = f"from:{node.module}:{node.level}"
                    else:
                        import_root = rendered
                    if previous is not None and previous != (rendered, import_root):
                        previous_rendered, previous_root = previous
                        compatible_namespace_imports = (
                            previous_root == import_root
                            and (
                                (isinstance(node, ast.Import) and item.asname is None)
                                or isinstance(node, ast.ImportFrom)
                            )
                        )
                        if not compatible_namespace_imports:
                            raise RuntimeError(
                                f"{candidate.name}: conflicting historical import alias "
                                f"{bound_name!r}: {previous_rendered!r} vs {rendered!r}"
                            )
                    imported_aliases[bound_name] = (rendered, import_root)
                if rendered not in seen_imports:
                    seen_imports.add(rendered)
                    inserted_imports.append(rendered)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name != "Migration":
                copied = RenameNames(rename_map).visit(ast.fix_missing_locations(node))
                inserted_nodes.append(ast.unparse(copied))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(target, ast.Name) and target.id in rename_map for target in targets):
                    copied = RenameNames(rename_map).visit(ast.fix_missing_locations(node))
                    inserted_nodes.append(ast.unparse(copied))

        for match in MODULE_PATTERN.finditer(source):
            if match.group("module") == module_name:
                old_callable = match.group("callable")
                if old_callable not in rename_map:
                    raise RuntimeError(
                        f"{candidate.name}: {module_name} has no top-level callable "
                        f"{old_callable!r}"
                    )
                module_callable_names[(module_name, old_callable)] = rename_map[old_callable]

    for (module_name, old_callable), new_callable in module_callable_names.items():
        source = source.replace(f"{module_name}.{old_callable}", new_callable)

    source = MODULE_PATTERN.sub(
        lambda match: module_callable_names[(match.group("module"), match.group("callable"))],
        source,
    )

    header = "\n".join(inserted_imports + ([""] if inserted_imports else []) + inserted_nodes)
    if header:
        source = header + "\n\n" + source

    if MODULE_NAME_PATTERN.search(source):
        raise RuntimeError(f"{candidate.name}: historical migration module reference remains")
    return source


def fold_rename_indexes_into_create_models(source: str) -> str:
    """Fold retained RenameIndex operations into the CreateModel definition."""
    pattern = re.compile(
        r"(?m)^        migrations\.RenameIndex\(\n"
        r"(?:(?!^        \),).)*?^        \),\n",
        re.DOTALL,
    )
    for block in reversed(list(pattern.finditer(source))):
        operation = block.group(0)
        old_match = re.search(r"old_name=['\"]([^'\"]+)['\"]", operation)
        new_match = re.search(r"new_name=['\"]([^'\"]+)['\"]", operation)
        if not old_match or not new_match:
            raise RuntimeError(f"Could not parse RenameIndex operation: {operation}")
        old_name, new_name = old_match.group(1), new_match.group(1)
        if source.count(old_name) < 2:
            raise RuntimeError(f"Expected old index {old_name!r} in CreateModel and RenameIndex")
        source = source[:block.start()] + source[block.end():]
        source = source.replace(old_name, new_name)
    if "migrations.RenameIndex(" in source:
        raise RuntimeError("Unfolded RenameIndex operation remains in squash file")
    return source


def remove_unused_create_delete_model_pairs(source: str, candidate: Path) -> str:
    """Remove a table's CreateModel/DeleteModel pair only when it is unused."""
    tree = ast.parse(source, filename=str(candidate))
    operations = None
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Migration":
            for child in node.body:
                if isinstance(child, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == "operations"
                    for target in child.targets
                ):
                    if isinstance(child.value, (ast.List, ast.Tuple)):
                        operations = child.value.elts
                    break
    if operations is None:
        raise RuntimeError(f"{candidate.name}: cannot locate Migration.operations")

    creates: dict[str, list[int]] = {}
    deletes: dict[str, list[int]] = {}
    for index, operation in enumerate(operations):
        if not isinstance(operation, ast.Call) or not isinstance(operation.func, ast.Attribute):
            continue
        if not isinstance(operation.func.value, ast.Name) or operation.func.value.id != "migrations":
            continue
        if operation.func.attr not in {"CreateModel", "DeleteModel"}:
            continue
        model_name = next(
            (
                keyword.value.value
                for keyword in operation.keywords
                if keyword.arg == "name" and isinstance(keyword.value, ast.Constant)
                and isinstance(keyword.value.value, str)
            ),
            None,
        )
        if model_name is None:
            continue
        target = creates if operation.func.attr == "CreateModel" else deletes
        target.setdefault(model_name.lower(), []).append(index)

    lines = source.splitlines(keepends=True)
    remove_ranges: list[tuple[int, int]] = []
    for model_name, create_indexes in creates.items():
        delete_indexes = deletes.get(model_name, [])
        if not delete_indexes:
            continue
        if len(create_indexes) != 1 or len(delete_indexes) != 1:
            raise RuntimeError(
                f"{candidate.name}: ambiguous CreateModel/DeleteModel history for {model_name}"
            )
        create_index, delete_index = create_indexes[0], delete_indexes[0]
        if create_index >= delete_index:
            raise RuntimeError(
                f"{candidate.name}: DeleteModel for {model_name} precedes its CreateModel"
            )

        model_token = model_name.lower()
        intermediate = operations[create_index + 1:delete_index]
        referenced = any(
            model_token in ast.unparse(operation).lower()
            for operation in intermediate
        )
        if referenced:
            raise RuntimeError(
                f"{candidate.name}: temporary table {model_name} is used before deletion; "
                "its data migration needs an explicit fresh-install/legacy-upgrade design"
            )

        for operation in (operations[create_index], operations[delete_index]):
            remove_ranges.append((operation.lineno - 1, operation.end_lineno))

    for start, end in sorted(remove_ranges, reverse=True):
        del lines[start:end]

    result = "".join(lines)
    remaining = ast.parse(result, filename=str(candidate))
    for node in ast.walk(remaining):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "migrations":
                if node.func.attr == "RenameIndex":
                    raise RuntimeError(f"{candidate.name}: RenameIndex was not folded")
    return result



def remove_legacy_only_fields(source: str, candidate: Path) -> str:
    """Keep obsolete columns out of fresh installs while retaining legacy files.

    Existing databases that completed the old chain are recognized through the
    replacement metadata. Databases that have not completed it continue using
    the untouched legacy migrations. These operations only preserve values in
    columns that are deliberately absent from the final model state.
    """
    if candidate.parent.name != "fleet":
        return source

    tree = ast.parse(source, filename=str(candidate))
    operations = None
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Migration":
            for child in node.body:
                if isinstance(child, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == "operations"
                    for target in child.targets
                ):
                    if isinstance(child.value, (ast.List, ast.Tuple)):
                        operations = child.value.elts
                    break
    if operations is None:
        raise RuntimeError(f"{candidate.name}: cannot locate Migration.operations")

    remove_ranges: list[tuple[int, int]] = []
    obsolete_create_fields = {
        ("deviceoperation", "replacement_method"),
        ("deviceoperation", "outcome_action"),
    }

    # These fields were only temporary historical storage. Their values were
    # copied into descriptions by old migrations; that transformation has
    # already run on databases whose legacy chain is fully applied.
    for operation in operations:
        if not isinstance(operation, ast.Call) or not isinstance(operation.func, ast.Attribute):
            continue
        op_name = operation.func.attr
        kwargs = {item.arg: item.value for item in operation.keywords}
        model_value = kwargs.get("model_name")
        field_value = kwargs.get("name")
        model_name = model_value.value.lower() if isinstance(model_value, ast.Constant) and isinstance(model_value.value, str) else None
        field_name = field_value.value if isinstance(field_value, ast.Constant) and isinstance(field_value.value, str) else None

        if op_name == "CreateModel":
            create_name = kwargs.get("name")
            create_model = create_name.value.lower() if isinstance(create_name, ast.Constant) and isinstance(create_name.value, str) else None
            fields_node = kwargs.get("fields")
            if create_model and isinstance(fields_node, (ast.List, ast.Tuple)):
                for field_node in fields_node.elts:
                    if not isinstance(field_node, ast.Tuple) or not field_node.elts:
                        continue
                    field_key = field_node.elts[0]
                    if isinstance(field_key, ast.Constant) and (create_model, field_key.value) in obsolete_create_fields:
                        remove_ranges.append((field_node.lineno - 1, field_node.end_lineno))

        if op_name == "RemoveField" and (model_name, field_name) in obsolete_create_fields:
            remove_ranges.append((operation.lineno - 1, operation.end_lineno))

        if op_name == "RunPython":
            code = kwargs.get("code") or (operation.args[0] if operation.args else None)
            callable_name = code.attr if isinstance(code, ast.Attribute) else None
            if callable_name and callable_name.endswith("preserve_legacy_operation_metadata"):
                remove_ranges.append((operation.lineno - 1, operation.end_lineno))

    # returned_at was introduced, removed, and later reintroduced with the
    # final return-tracking semantics. Drop only the obsolete first lifecycle.
    returned_adds: list[int] = []
    returned_removes: list[int] = []
    preserve_return_indexes: list[int] = []
    for index, operation in enumerate(operations):
        if not isinstance(operation, ast.Call) or not isinstance(operation.func, ast.Attribute):
            continue
        kwargs = {item.arg: item.value for item in operation.keywords}
        model_value, field_value = kwargs.get("model_name"), kwargs.get("name")
        model_name = model_value.value.lower() if isinstance(model_value, ast.Constant) and isinstance(model_value.value, str) else None
        field_name = field_value.value if isinstance(field_value, ast.Constant) and isinstance(field_value.value, str) else None
        if (model_name, field_name) == ("devicereplacementrelation", "returned_at"):
            if operation.func.attr == "AddField":
                returned_adds.append(index)
            elif operation.func.attr == "RemoveField":
                returned_removes.append(index)
        if operation.func.attr == "RunPython":
            code = kwargs.get("code") or (operation.args[0] if operation.args else None)
            if isinstance(code, ast.Attribute) and code.attr.endswith("preserve_legacy_return_timestamp"):
                preserve_return_indexes.append(index)

    if returned_removes:
        if len(returned_removes) != 1:
            raise RuntimeError(f"{candidate.name}: expected one obsolete returned_at removal")
        remove_index = returned_removes[0]
        earlier = [index for index in returned_adds if index < remove_index]
        later = [index for index in returned_adds if index > remove_index]
        if len(earlier) != 1 or not later or len(preserve_return_indexes) != 1:
            raise RuntimeError(
                f"{candidate.name}: cannot safely isolate the obsolete returned_at lifecycle"
            )
        for index in [earlier[0], remove_index, *preserve_return_indexes]:
            operation = operations[index]
            remove_ranges.append((operation.lineno - 1, operation.end_lineno))

    lines = source.splitlines(keepends=True)
    for start, end in sorted(set(remove_ranges), reverse=True):
        del lines[start:end]
    result = "".join(lines)

    # Guard the intended final schema: these obsolete fields must not be
    # created, altered, or dropped by a clean-install replacement migration.
    check = ast.parse(result, filename=str(candidate))
    final_returned_adds = 0
    for node in ast.walk(check):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in {"AddField", "RemoveField", "AlterField"}:
            continue
        kwargs = {item.arg: item.value for item in node.keywords}
        model_value, field_value = kwargs.get("model_name"), kwargs.get("name")
        model_name = model_value.value.lower() if isinstance(model_value, ast.Constant) and isinstance(model_value.value, str) else None
        field_name = field_value.value if isinstance(field_value, ast.Constant) and isinstance(field_value.value, str) else None
        if (model_name, field_name) in obsolete_create_fields:
            raise RuntimeError(
                f"{candidate.name}: obsolete field lifecycle remains for {model_name}.{field_name}"
            )
        if (model_name, field_name) == ("devicereplacementrelation", "returned_at"):
            if node.func.attr != "AddField":
                raise RuntimeError(
                    f"{candidate.name}: obsolete returned_at removal/alteration remains"
                )
            final_returned_adds += 1
    if final_returned_adds != 1:
        raise RuntimeError(
            f"{candidate.name}: expected exactly one final returned_at AddField, "
            f"found {final_returned_adds}"
        )
    return result


def main() -> None:
    candidates = sorted(ROOT.glob("*/*_squashed_*.py"))
    if not candidates:
        raise RuntimeError(f"No squash candidates found under {ROOT}")

    for path in candidates:
        source = path.read_text(encoding="utf-8")
        source = inline_historical_callables(source, path)
        source = remove_legacy_only_fields(source, path)
        source = fold_rename_indexes_into_create_models(source)
        source = remove_unused_create_delete_model_pairs(source, path)

        # The optimized migration must not import or reference historical files.
        if MODULE_NAME_PATTERN.search(source):
            raise RuntimeError(f"{path.name}: old migration dependency remains")
        ast.parse(source, filename=str(path))
        path.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    main()
