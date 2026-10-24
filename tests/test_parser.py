"""Pure parser tests: no database or Flask needed (run with `python -m pytest` or `python -m unittest`)."""
import importlib.util
import os
import unittest

_spec = importlib.util.spec_from_file_location(
    "parser", os.path.join(os.path.dirname(__file__), "..", "app", "services", "parser.py"))
parser = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(parser)
P = parser.parse_command

CASES = [  # text, action, code, pack, qty
    ("Add TLI1 basecode 1ltr 1", "IN", "TLI1", 1.0, 1),
    ("Add PB5 4 litre 10 cans", "IN", "PB5", 4.0, 10),
    ("PB6 20L ke 5 can add karo", "IN", "PB6", 20.0, 5),
    ("Power Bright PB5 1L ke 3 can out karo", "OUT", "PB5", 1.0, 3),
    ("PB13 10 litre ke 2 can nikalo", "OUT", "PB13", 10.0, 2),
    ("PB5 1L ka kitna stock hai?", "QUERY", "PB5", 1.0, None),
    ("pb5 1 liter 2 cans add", "IN", "PB5", 1.0, 2),
    ("PB5 1 लीटर ke 2 can add karo", "IN", "PB5", 1.0, 2),
    ("PB5 ४ litre ke 2 can out", "OUT", "PB5", 4.0, 2),
]


class ParserTests(unittest.TestCase):
    def test_examples(self):
        for text, action, code, pack, qty in CASES:
            with self.subTest(text=text):
                r = P(text)
                self.assertEqual((r["action"], r["base_code"], r["pack_litres"], r["quantity"]),
                                 (action, code, pack, qty))

    def test_category_and_product_queries(self):
        r = P("Exterior economy me total stock kitna hai?")
        self.assertEqual((r["action"], r["residual"], r["base_code"]), ("QUERY", "exterior economy", None))
        r = P("Power Bright ke saare base aur stock dikhao")
        self.assertEqual((r["action"], r["residual"]), ("QUERY", "power bright"))
        r = P("Power Bright PB5 1L ke 3 can out karo")
        self.assertEqual(r["residual"], "power bright")

    def test_missing_pack_is_not_guessed(self):
        r = P("Add PB5 10 cans")
        self.assertIsNone(r["pack_litres"])
        self.assertEqual(r["quantity"], 10)

    def test_conflicting_input_is_flagged(self):
        self.assertIn("both_in_and_out", P("add pb5 out 2")["notes"])
        self.assertIn("multiple_packs", P("add pb5 1L 4L 2 cans")["notes"])
        self.assertIsNone(P("add pb5 1L 4L 2 cans")["pack_litres"])

    def test_not_a_command(self):
        self.assertEqual(P("hello there")["action"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
