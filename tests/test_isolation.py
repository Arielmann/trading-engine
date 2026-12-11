"""The journal must never feed strategy evaluation (spec B10b).

Fails if any module in the protected list imports tr.journal. The list grows as the
harness, gate, strategies, roster and monitoring modules are added.
"""
import ast
import pathlib
import unittest

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "tr"
PROTECTED_PREFIXES = ("formulas", "harness", "gate", "strategies", "roster", "monitoring", "data")


def imports_journal(path: pathlib.Path) -> bool:
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(("journal" in a.name or "todo" in a.name) for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom):
            if (node.module and ("journal" in node.module or "todo" in node.module)) or any(a.name in ("journal", "todo") for a in node.names):
                return True
    return False


class Isolation(unittest.TestCase):
    def test_protected_modules_do_not_import_journal(self):
        offenders = [
            str(p.relative_to(SRC))
            for p in SRC.rglob("*.py")
            if p.relative_to(SRC).parts[0].split(".")[0].startswith(PROTECTED_PREFIXES) and imports_journal(p)
        ]
        self.assertEqual(offenders, [])

    def test_detector_catches_a_violation(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            fake = pathlib.Path(d) / "probe.py"
            fake.write_text("from tr import journal\n")
            self.assertTrue(imports_journal(fake))
