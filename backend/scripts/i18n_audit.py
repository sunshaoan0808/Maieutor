"""Ensure every backend t("中文", locale) literal has an English translation."""
from __future__ import annotations

import ast
import json
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1] / "app"
    translations = json.loads((root / "i18n" / "en-US.json").read_text(encoding="utf-8"))
    missing: list[str] = []
    count = 0
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if node.func.id != "t" or not node.args:
                continue
            source = node.args[0]
            if not isinstance(source, ast.Constant) or not isinstance(source.value, str):
                continue
            literal = source.value
            if not any("一" <= c <= "龥" for c in literal):
                continue
            count += 1
            if not translations.get(literal):
                missing.append(f"{path.relative_to(root)}:{node.lineno}: {literal}")
    if missing:
        print("Missing backend English translations:\n" + "\n".join(missing))
        return 1
    print(f"Backend i18n audit ok: {count} translated source literal(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
