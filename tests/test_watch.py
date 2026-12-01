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

    def test_no_save_and_torn_line(self):
        run(["watch", "1234567890", "--history", self.hist, "--no-save"], FakeApple())
        self.assertEqual(watch.load(self.hist), [])
        run(["watch", "1234567890", "--history", self.hist], FakeApple())
        with open(self.hist, "a") as fh:
            fh.write("{broken\n")
        self.assertEqual(len(watch.load(self.hist)), 1)

    def test_watch_trend_skips_non_records(self):
        first = {
            "time": "2026-11-01T00:00:00Z",
            "app_id": APP["trackId"],
            "country": "us",
            "version": "3.0.0",
        }
        second = dict(first, time="2026-11-02T00:00:00Z", version=APP["version"])
        watch.append(self.hist, first)
        with open(self.hist, "a", encoding="utf-8") as fh:
            fh.write("null\n[]\n42\n{broken\n\n")
        watch.append(self.hist, second)

        args = ["watch", str(APP["trackId"]), "--history", self.hist, "--no-save"]
        code, text = run(args, FakeApple())

        self.assertEqual(code, 0)
        self.assertIn("2 snapshot(s)", text)
        self.assertEqual(
            [line.split()[:2] for line in text.splitlines()[-2:]],
            [[first["time"], first["version"]], [second["time"], second["version"]]],
        )
        self.assertEqual(watch.load(self.hist), [first, second])

    def test_unterminated_tail_does_not_swallow_the_next_snapshot(self):
        args = ["watch", "1234567890", "--history", self.hist, "--format", "json"]
        for tail, intact in ((b'{"app_id":1}', True),
                             (b'{"broken"', False),
                             (b'{"name":"' + "注".encode("utf-8")[:2], False)):
            with self.subTest(tail=tail):
                os.makedirs(os.path.dirname(self.hist), exist_ok=True)
                original = b'{"app_id":0}\n' + tail
                with open(self.hist, "wb") as fh:
                    fh.write(original)
                code, output = run(args, FakeApple())
                self.assertEqual(code, 0)
                snapshot = json.loads(output)["snapshot"]
                expected = [{"app_id": 0}, {"app_id": 1}] if intact else [{"app_id": 0}]
                self.assertEqual(watch.load(self.hist), expected + [snapshot])
                with open(self.hist, "rb") as fh:
                    self.assertTrue(fh.read().startswith(original + b"\n{"))

    def test_old_non_finite_ratings_are_missing_in_cli_reports(self):
        fake = FakeApple(entries=[])
        args = ["watch", "1234567890", "--history", self.hist, "--no-save", "--fail-on-change"]
        _, first = run(args + ["--format", "json"], fake)
        previous = dict(json.loads(first)["snapshot"], name="草稿", lifetime_average=float("nan"),
                        recent_written_average=float("inf"), last_n_days_average=float("-inf"), gap=float("inf"))
        history = json.dumps(previous, ensure_ascii=False).replace('"gap": Infinity', '"gap": 1e400').encode("utf-8")
        os.makedirs(os.path.dirname(self.hist), exist_ok=True)
        with open(self.hist, "wb") as fh:
            fh.write(history)

        def reject_nonstandard_number(value):
            self.fail(f"Unexpected non-JSON number in CLI output: {value}")

        text_code, text = run(args, fake)
        json_code, output = run(args + ["--format", "json"], fake)
        self.assertEqual(text_code, json_code)
        self.assertEqual(json_code, 0)
        previous = json.loads(output, parse_constant=reject_nonstandard_number)["previous"]
        self.assertEqual(previous["name"], "草稿")
        for key in ("lifetime_average", "recent_written_average", "last_n_days_average", "gap"):
            self.assertIsNone(previous[key])
        self.assertIn("No meaningful change", text)
        with open(self.hist, "rb") as fh:
            self.assertEqual(fh.read(), history)

    def test_normal_appends_write_one_line_per_observation(self):
        watch.append(self.hist, {"name": "草稿"})
        watch.append(self.hist, {"name": "second"})
        with open(self.hist, "rb") as fh:
            lines = fh.read().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual([json.loads(line) for line in lines], [{"name": "草稿"}, {"name": "second"}])

    def test_improvement_is_not_worse(self):
        a = {"lifetime_average": 4.0, "gap_level": "drifting", "regressions": []}
        b = {"lifetime_average": 4.4, "gap_level": "in line", "regressions": []}
        self.assertFalse(watch.worsened(a, b))
        self.assertTrue(watch.worsened(b, a))


if __name__ == "__main__":
    unittest.main()
