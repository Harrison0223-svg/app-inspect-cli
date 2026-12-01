import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app_inspect import cli, watch  # noqa: E402
from fakeapple import FakeApple, APP, entry  # noqa: E402


def run(args, fake):
    out = io.StringIO()
    code = cli.main(args, get=fake, out=out)
    return code, out.getvalue()


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.hist = os.path.join(self.dir, "sub", "h.jsonl")

    def test_first_run_then_unchanged(self):
        code, text = run(["watch", "1234567890", "--history", self.hist], FakeApple())
        self.assertEqual(code, 0)
        self.assertIn("First snapshot", text)
        code, text = run(["watch", "1234567890", "--history", self.hist], FakeApple())
        self.assertIn("No meaningful change", text)
        self.assertEqual(len(watch.load(self.hist)), 2)

    def test_rating_drop_and_new_version_fail_on_change(self):
        run(["watch", "1234567890", "--history", self.hist], FakeApple())
        worse = dict(APP, averageUserRating=4.5, version="3.2.0")
        code, text = run(["watch", "1234567890", "--history", self.hist, "--fail-on-change"], FakeApple(app=worse))
        self.assertEqual(code, cli.EXIT_CHANGE)
        self.assertIn("Lifetime rating fell: 4.8 -> 4.5", text)
        self.assertIn("New version: 3.1.0 -> 3.2.0", text)

    def test_exact_decimal_threshold_applies_to_falls_and_rises(self):
        args = ["watch", "1234567890", "--history", self.hist, "--fail-on-change"]
        run(args, FakeApple(app=dict(APP, averageUserRating=4.1)))
        code, text = run(args, FakeApple(app=dict(APP, averageUserRating=4.0)))
        self.assertEqual(code, cli.EXIT_CHANGE)
        self.assertIn("Lifetime rating fell: 4.1 -> 4.0", text)
        code, text = run(args, FakeApple(app=dict(APP, averageUserRating=4.1)))
        self.assertEqual(code, 0)
        self.assertIn("Lifetime rating rose: 4.0 -> 4.1", text)

    def test_min_drop_preserves_the_cli_decimal_value(self):
        args = ["watch", "1234567890", "--history", self.hist, "--fail-on-change"]
        run(args, FakeApple(app=dict(APP, averageUserRating=4.1)))
        for threshold, expected in (("0.100000000000000001", 0), ("0.100000000000000000", cli.EXIT_CHANGE)):
            with self.subTest(threshold=threshold):
                flags = ["--no-save", "--min-drop", threshold]
                text_code, text = run(args + flags, FakeApple(app=dict(APP, averageUserRating=4.0)))
                json_code, payload = run(args + flags + ["--format", "json"], FakeApple(app=dict(APP, averageUserRating=4.0)))
                self.assertEqual(text_code, expected)
                self.assertEqual(json_code, expected)
                notes = json.loads(payload)["changes"]
                self.assertEqual(notes, ["Lifetime rating fell: 4.1 -> 4.0."] if expected else
                                 ["No meaningful change since the last snapshot."])
                self.assertIn(notes[0], text)

    def test_zero_threshold_ignores_unchanged_ratings(self):
        args = ["watch", "1234567890", "--history", self.hist, "--fail-on-change", "--min-drop", "0"]
        run(args, FakeApple())
        code, text = run(args, FakeApple())
        self.assertEqual(code, 0)
        self.assertIn("No meaningful change", text)

    def test_finer_decimal_ratings_in_existing_history(self):
        before = {"recent_written_average": 4.245}
        after = {"recent_written_average": 4.235}
        self.assertTrue(watch.worsened(before, after, 0.01))
        self.assertFalse(watch.worsened(before, after, 0.011))
        self.assertFalse(watch.worsened({}, after, 0))

    def test_nonfinite_historical_rating_is_treated_as_missing(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value):
                before = {"lifetime_average": value}
                after = {"lifetime_average": 4.0}
                self.assertFalse(watch.worsened(before, after))
                self.assertEqual(watch.changes(before, after), ["No meaningful change since the last snapshot."])

    def test_reject_invalid_threshold_before_recording(self):
        for threshold in ("-0.1", "inf", "nan", "-1e-1000", "not-a-number"):
            with self.subTest(threshold=threshold):
                with contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as caught:
                    run(["watch", "1234567890", "--history", self.hist, "--min-drop=" + threshold], FakeApple())
                self.assertEqual(caught.exception.code, 2)
                self.assertIn("finite, non-negative", errors.getvalue())
                self.assertFalse(os.path.exists(self.hist))

    def test_no_save_and_torn_line(self):
        run(["watch", "1234567890", "--history", self.hist, "--no-save"], FakeApple())
        self.assertEqual(watch.load(self.hist), [])
        run(["watch", "1234567890", "--history", self.hist], FakeApple())
        with open(self.hist, "a") as fh:
            fh.write("{broken\n")
        self.assertEqual(len(watch.load(self.hist)), 1)

    def test_improvement_is_not_worse(self):
        a = {"lifetime_average": 4.0, "gap_level": "drifting", "regressions": []}
        b = {"lifetime_average": 4.4, "gap_level": "in line", "regressions": []}
        self.assertFalse(watch.worsened(a, b))
        self.assertTrue(watch.worsened(b, a))


if __name__ == "__main__":
    unittest.main()
