import ast
import collections
import pathlib
import unittest

from subvision.i18n import set_ui_language, ui
from subvision.translator import _is_model_corruption_error

ROOT = pathlib.Path(__file__).resolve().parent.parent


def ui_calls():
    for path in [ROOT / "main.py", *sorted((ROOT / "subvision").glob("*.py"))]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "ui":
                yield f"{path.name}:{node.lineno}", node


def fields(node):
    return collections.Counter(
        (ast.dump(n.value), n.conversion, ast.dump(n.format_spec) if n.format_spec else "")
        for n in ast.walk(node)
        if isinstance(n, ast.FormattedValue)
    )


class TestInterfaceLanguage(unittest.TestCase):
    def tearDown(self):
        set_ui_language("en")

    def test_ui_picks_the_chosen_language(self):
        set_ui_language("tr")
        self.assertEqual(ui("Save", "Kaydet"), "Kaydet")
        set_ui_language("en")
        self.assertEqual(ui("Save", "Kaydet"), "Save")

    def test_both_versions_of_every_string_fill_in_the_same_values(self):
        calls = list(ui_calls())
        self.assertGreater(len(calls), 200)
        for where, call in calls:
            english, turkish = call.args
            self.assertEqual(fields(english), fields(turkish), where)

    def test_no_text_is_translated_before_the_language_is_chosen(self):
        for path in [ROOT / "main.py", *sorted((ROOT / "subvision").glob("*.py"))]:
            pending = [ast.parse(path.read_text(encoding="utf-8"))]
            while pending:  # module and class bodies only: functions run later
                node = pending.pop()
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                    continue
                self.assertNotEqual(getattr(getattr(node, "func", None), "id", ""), "ui", path.name)
                pending.extend(ast.iter_child_nodes(node))

    def test_errors_are_classified_the_same_in_both_languages(self):
        for message in (
            "CTranslate2 failed: no CPU compute type could start (int8: not found)",
            "CTranslate2 hiçbir CPU hesaplama tipiyle başlatılamadı (int8: not found)",
            "Model loading cancelled.",
            "Model yüklemesi iptal edildi.",
        ):
            self.assertFalse(_is_model_corruption_error(RuntimeError(message)), message)


if __name__ == "__main__":
    unittest.main()
