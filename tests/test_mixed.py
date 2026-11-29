"""WP2: the mixed-model committee. Three solvers on different models, judged by a fourth."""
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from evoharness.cli import PRESETS, main
from evoharness.mixed import resolve_mixed_models, validate_mixed

ROOT = Path(__file__).resolve().parents[1]
FOUR = ["a/one", "b/two", "c/three", "d/judge"]


def reply(text):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
                           usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))


class Validation(unittest.TestCase):
    """A committee of one model shares one set of blind spots; the point of 'mixed' is that it can't be that."""

    def test_four_distinct_models_pass_and_keep_their_order(self):
        self.assertEqual([e["name"] for e in validate_mixed(FOUR, {})], FOUR)

    def test_wrong_count_is_rejected(self):
        for entries in ([], FOUR[:3], FOUR + ["e/extra"]):
            with self.subTest(n=len(entries)), self.assertRaisesRegex(ValueError, "exactly four"):
                validate_mixed(entries, {})

    def test_every_solver_must_be_a_different_model(self):
        for entries in (["a/one", "a/one", "a/one", "d/judge"], ["a/one", "a/one", "b/two", "d/judge"]):
            with self.subTest(entries=entries), self.assertRaisesRegex(ValueError, "three different solver"):
                validate_mixed(entries, {})

    def test_spelling_tricks_do_not_make_one_model_look_like_two(self):
        same = [
            (["OpenAI/m", "openai/m", "c/three", "d/judge"], "three different solver"),
            (["a/one", "b/two", "c/three", "A/ONE"], "judge"),
        ]
        for entries, message in same:
            with self.subTest(entries=entries), self.assertRaisesRegex(ValueError, message):
                validate_mixed(entries, {})

    def test_the_judge_must_not_be_one_of_the_solvers(self):
        with self.assertRaisesRegex(ValueError, "judge"):
            validate_mixed(["a/one", "b/two", "c/three", "b/two"], {})

    def test_same_name_on_a_different_endpoint_is_rejected_for_solvers(self):
        with self.assertRaisesRegex(ValueError, "three different solver"):
            validate_mixed([{"name": "m", "api_base": "http://one/v1"},
                            {"name": "m", "api_base": "http://two/v1"}, "c/three", "d/judge"], {})

    def test_same_name_on_a_different_endpoint_is_rejected_for_the_judge(self):
        with self.assertRaisesRegex(ValueError, "judge"):
            validate_mixed([{"name": "m", "api_base": "http://one/v1"}, "b/two", "c/three",
                            {"name": "m", "api_base": "http://two/v1"}], {})

    def test_ollama_and_ollama_chat_are_the_same_model(self):
        for entries, message in (
            (["ollama/m", "ollama_chat/m", "c/three", "d/judge"], "three different solver"),
            (["ollama_chat/m", "b/two", "c/three", "ollama/m"], "judge"),
        ):
            with self.subTest(entries=entries), self.assertRaisesRegex(ValueError, message):
                validate_mixed(entries, {})

    def test_ollama_chat_names_are_preserved_for_the_provider(self):
        entries = ["ollama_chat/m"] + FOUR[1:]
        self.assertEqual([m["name"] for m in validate_mixed(entries, {})], entries)

    def test_a_raw_api_key_is_refused_without_echoing_it(self):
        entries = [{"name": "a/one", "api_key": "sk-SECRET-VALUE"}] + FOUR[1:]
        with self.assertRaises(ValueError) as cm:
            validate_mixed(entries, {})
        self.assertIn("api_key_env", str(cm.exception))
        self.assertNotIn("sk-SECRET-VALUE", str(cm.exception))

    def test_unknown_fields_bad_names_and_bad_prices_are_rejected(self):
        for bad in ({"name": "a/one", "temperature": 1}, {"name": ""}, {"nam": "a/one"}, 7,
                    {"name": "a/one", "price_in": -1}, {"name": "a/one", "price_out": "cheap"},
                    {"name": "a/one", "price_in": float("nan")}, {"name": "a/one", "price_out": float("inf")},
                    {"name": "a/one", "api_base": 5}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_mixed([bad] + FOUR[1:], {})

    def test_huge_input_price_is_rejected_with_the_normal_price_error(self):
        with self.assertRaisesRegex(ValueError, "'price_in' must be a finite, nonnegative number"):
            validate_mixed([{"name": "a/one", "price_in": 10**400}] + FOUR[1:], {})

    def test_huge_output_price_is_rejected_with_the_normal_price_error(self):
        with self.assertRaisesRegex(ValueError, "'price_out' must be a finite, nonnegative number"):
            validate_mixed([{"name": "a/one", "price_out": 10**400}] + FOUR[1:], {})

    def test_boolean_prices_are_rejected(self):
        for field in ("price_in", "price_out"):
            for value in (True, False):
                with self.subTest(field=field, value=value), \
                        self.assertRaisesRegex(ValueError, f"'{field}' must be a finite, nonnegative number"):
                    validate_mixed([{"name": "a/one", field: value}] + FOUR[1:], {})

    def test_unknown_field_names_are_not_echoed(self):
        with self.assertRaises(ValueError) as cm:
            validate_mixed([{"name": "a/one", "sk-SECRET-AS-A-FIELD": 1}] + FOUR[1:], {})
        self.assertIn("allowed fields", str(cm.exception))
        self.assertNotIn("sk-SECRET-AS-A-FIELD", str(cm.exception))

    def test_a_key_pasted_where_the_variable_name_belongs_is_not_echoed(self):
        for pasted in ("sk-live-SECRET-123", "sk_live SECRET", "Bearer abc.def"):
            with self.subTest(pasted=pasted), self.assertRaises(ValueError) as cm:
                validate_mixed([{"name": "a/one", "api_key_env": pasted}] + FOUR[1:], {})
            self.assertIn("NAME of an environment variable", str(cm.exception))
            self.assertNotIn(pasted, str(cm.exception))

    def test_a_named_key_variable_must_be_set_before_any_request(self):
        entries = [{"name": "a/one", "api_key_env": "ONE_KEY"}] + FOUR[1:]
        message = "mixed model 0: the environment variable named in 'api_key_env' is not set"
        with self.assertRaisesRegex(ValueError, message):
            validate_mixed(entries, {})
        with self.assertRaisesRegex(ValueError, message):
            validate_mixed(entries, {"ONE_KEY": ""})
        self.assertEqual(validate_mixed(entries, {"ONE_KEY": "x"})[0]["api_key_env"], "ONE_KEY")

    def test_an_identifier_shaped_pasted_key_is_not_echoed(self):
        pasted = "AIzaSyFAKEKEY123"
        with self.assertRaises(ValueError) as cm:
            validate_mixed([{"name": "a/one", "api_key_env": pasted}] + FOUR[1:], {})
        self.assertNotIn(pasted, str(cm.exception))
        self.assertIn("mixed model 0", str(cm.exception))
        self.assertIn("'api_key_env' is not set", str(cm.exception))


class Resolution(unittest.TestCase):
    """Order: --models, then --models-file, then $EVOHARNESS_MODELS_FILE, then the user's config file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)

    def write(self, name, payload):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
        return path

    def names(self, **kw):
        kw.setdefault("env", {})
        return [e["name"] for e in resolve_mixed_models(home=self.home, **kw)]

    def test_models_flag_wins_over_env_and_home(self):
        f = self.write("f.json", {"mixed": ["f/1", "f/2", "f/3", "f/4"]})
        self.write(".config/evoharness/models.json", {"mixed": ["h/1", "h/2", "h/3", "h/4"]})
        self.assertEqual(self.names(models=",".join(FOUR), env={"EVOHARNESS_MODELS_FILE": str(f)}), FOUR)

    def test_both_flags_together_are_an_error_not_a_silent_pick(self):
        f = self.write("f.json", {"mixed": ["f/1", "f/2", "f/3", "f/4"]})
        with self.assertRaisesRegex(ValueError, "not both"):
            self.names(models=",".join(FOUR), models_file=str(f))

    def test_an_empty_file_flag_is_an_error_and_tilde_is_expanded(self):
        with self.assertRaisesRegex(ValueError, "needs a path"):
            self.names(models_file="")
        self.write("t.json", {"mixed": ["t/1", "t/2", "t/3", "t/4"]})
        with patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}):
            self.assertEqual(self.names(models_file="~/t.json")[0], "t/1")
            self.assertEqual(self.names(env={"EVOHARNESS_MODELS_FILE": "~/t.json"})[0], "t/1")

    def test_an_empty_file_flag_does_not_fall_through_to_env_or_home(self):
        env_file = self.write("env.json", {"mixed": ["e/1", "e/2", "e/3", "e/4"]})
        self.write(".config/evoharness/models.json", {"mixed": ["h/1", "h/2", "h/3", "h/4"]})
        for env in ({"EVOHARNESS_MODELS_FILE": str(env_file)}, {}):
            with self.subTest(env=env), self.assertRaisesRegex(ValueError, "needs a path"):
                self.names(models_file="", env=env)

    def test_models_file_flag_beats_env_and_home(self):
        f = self.write("f.json", {"mixed": ["f/1", "f/2", "f/3", "f/4"]})
        e = self.write("e.json", {"mixed": ["e/1", "e/2", "e/3", "e/4"]})
        self.assertEqual(self.names(models_file=str(f), env={"EVOHARNESS_MODELS_FILE": str(e)})[0], "f/1")

    def test_env_file_beats_home_and_home_is_the_last_resort(self):
        e = self.write("e.json", {"mixed": ["e/1", "e/2", "e/3", "e/4"]})
        self.write(".config/evoharness/models.json", {"mixed": ["h/1", "h/2", "h/3", "h/4"]})
        self.assertEqual(self.names(env={"EVOHARNESS_MODELS_FILE": str(e)})[0], "e/1")
        self.assertEqual(self.names()[0], "h/1")

    def test_nothing_configured_says_how_to_configure(self):
        with self.assertRaisesRegex(ValueError, "--models"):
            self.names()

    def test_models_flag_tolerates_spaces_and_rejects_blanks(self):
        self.assertEqual(self.names(models=" a/one , b/two,c/three ,d/judge "), FOUR)
        for bad in ("a/one,,c/three,d/judge", "a/one,b/two,c/three,d/judge,", ""):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "exactly four"):
                self.names(models=bad)

    def test_a_broken_file_is_reported_without_its_contents(self):
        bad = self.write("bad.json", '{"mixed": ["a/one", SECRET-TOKEN-123')
        for path, pattern in ((bad, "not valid JSON"), (self.home / "missing.json", "cannot read"),
                              (self.write("nolist.json", {"other": 1}), "'mixed'")):
            with self.subTest(path=path.name), self.assertRaisesRegex(ValueError, pattern) as cm:
                self.names(models_file=str(path))
            self.assertNotIn("SECRET-TOKEN-123", str(cm.exception))


class Command(unittest.TestCase):
    def setUp(self):
        self.completion = Mock(side_effect=lambda **kw: reply("a worked solution\nAnswer: 42"))
        patcher = patch.dict(sys.modules, {"litellm": SimpleNamespace(completion=self.completion),
                                           "dotenv": SimpleNamespace(load_dotenv=Mock())})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {"LLM_MODEL": "", "LLM_API_BASE": "", "LLM_API_KEY": "",
                                      "EVOHARNESS_MODELS_FILE": "", "HOME": self.tmp.name,
                                      "USERPROFILE": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main(list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_each_agent_runs_on_its_own_model_and_no_global_model_is_needed(self):
        code, out, err = self.run_cli("--preset", "mixed", "--models", ",".join(FOUR), "--prompt", "p",
                                      "--parallel", "1")
        self.assertEqual(code, 0, err)
        called = [c.kwargs["model"] for c in self.completion.call_args_list]
        self.assertEqual(called, FOUR)  # three solvers in order, then the judge
        for k, name in enumerate(FOUR):
            self.assertIn(f"--- Agent {k} [{name}]", out)

    def test_the_judge_sees_agents_not_model_names(self):
        self.run_cli("--preset", "mixed", "--models", ",".join(FOUR), "--prompt", "p", "--parallel", "1")
        judge_prompt = self.completion.call_args_list[-1].kwargs["messages"][0]["content"]
        for k in range(3):
            self.assertIn(f"[input from agent {k}]", judge_prompt)
        for name in FOUR:  # a judge that sees brand names can favour one
            self.assertNotIn(name, judge_prompt)

    def test_a_models_file_supplies_endpoints_keys_and_prices(self):
        tokens = dict(zip(FOUR, ((11, 3), (23, 7), (37, 13), (53, 19))))

        def priced_reply(**kw):
            response = reply("a worked solution\nAnswer: 42")
            response.usage.prompt_tokens, response.usage.completion_tokens = tokens[kw["model"]]
            return response

        self.completion.side_effect = priced_reply
        path = Path(self.tmp.name) / "models.json"
        path.write_text(json.dumps({"mixed": [
            {"name": "a/one", "api_base": "http://one/v1", "api_key_env": "ONE_KEY", "price_in": 1, "price_out": 2},
            {"name": "b/two", "price_in": 10, "price_out": 20},
            {"name": "c/three", "price_in": 100, "price_out": 200},
            {"name": "d/judge", "api_base": "http://judge/v1", "price_in": 1000, "price_out": 2000}]}),
            encoding="utf-8")
        argv = ("--preset", "mixed", "--models-file", str(path), "--prompt", "p", "--parallel", "1")
        with patch.dict(os.environ, {"ONE_KEY": "key-for-one"}):
            code, out, err = self.run_cli(*argv, "--json")
            code_text, out_text, _ = self.run_cli(*argv)
        self.assertEqual((code, code_text), (0, 0), err)
        first, last = self.completion.call_args_list[0].kwargs, self.completion.call_args_list[3].kwargs
        self.assertEqual((first["api_base"], first["api_key"]), ("http://one/v1", "key-for-one"))
        self.assertEqual(last["api_base"], "http://judge/v1")
        self.assertNotIn("api_key", last)
        # Different usage per model makes assigning a price to the wrong model change the total.
        prices = ((1, 2), (10, 20), (100, 200), (1000, 2000))
        expected = sum(tin * pin + tout * pout for (tin, tout), (pin, pout)
                       in zip(tokens.values(), prices)) / 1e6
        self.assertAlmostEqual(json.loads(out)["cost"], expected, places=12)
        # Prices came from the file, not from --price-in/--price-out: the text report must still show cost.
        self.assertIn(f"Nominal inference cost: ${expected:.6f}", out_text)
        self.assertNotIn("Cost tracking disabled", out_text)

    def test_misconfiguration_fails_before_any_model_call(self):
        cases = [
            (["--preset", "mixed", "--prompt", "p"], "--models"),
            (["--preset", "mixed", "--models", "a/one,b/two,c/three", "--prompt", "p"], "exactly four"),
            (["--preset", "mixed", "--models", "a/one,b/two,c/three,a/one", "--prompt", "p"], "judge"),
            (["--preset", "committee", "--model", "m", "--models", ",".join(FOUR), "--prompt", "p"], "mixed"),
            (["--preset", "committee", "--model", "m", "--models", "", "--prompt", "p"], "mixed"),
            (["--preset", "committee", "--model", "m", "--models-file", "", "--prompt", "p"], "mixed"),
            (["--preset", "mixed", "--models", ",".join(FOUR), "--models-file", "x.json", "--prompt", "p"],
             "not both"),
            (["--preset", "mixed", "--api-base", "http://h/v1", "--prompt", "p", "--models",
              "m,c/three,d/four,e/judge", "--models-file", ""], "not both"),
        ]
        for argv, expected in cases:
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv)
                self.assertEqual(code, 2)
                self.assertIn(expected, err)
        self.assertEqual(self.completion.call_count, 0)

    def test_a_missing_key_variable_fails_before_any_model_call(self):
        path = Path(self.tmp.name) / "models.json"
        path.write_text(json.dumps({"mixed": [{"name": "a/one", "api_key_env": "ABSENT_KEY"}] + FOUR[1:]}),
                        encoding="utf-8")
        code, _, err = self.run_cli("--preset", "mixed", "--models-file", str(path), "--prompt", "p")
        self.assertEqual(code, 2)
        self.assertIn("mixed model 0: the environment variable named in 'api_key_env' is not set", err)
        self.assertNotIn("ABSENT_KEY", err)
        self.assertEqual(self.completion.call_count, 0)

    def test_huge_prices_fail_before_any_model_call(self):
        path = Path(self.tmp.name) / "models.json"
        for field in ("price_in", "price_out"):
            path.write_text(json.dumps({"mixed": [{"name": "a/one", field: 10**400}] + FOUR[1:]}),
                            encoding="utf-8")
            with self.subTest(field=field):
                code, _, err = self.run_cli("--preset", "mixed", "--models-file", str(path), "--prompt", "p")
                self.assertEqual(code, 2)
                self.assertIn(f"'{field}' must be a finite, nonnegative number", err)
                self.completion.assert_not_called()

    def test_the_user_config_file_is_found_under_home(self):
        cfg = Path(self.tmp.name) / ".config" / "evoharness" / "models.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"mixed": FOUR}), encoding="utf-8")
        code, _, err = self.run_cli("--preset", "mixed", "--prompt", "p", "--quiet")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.completion.call_count, 4)

    def test_mixed_is_listed_and_uses_the_committee_roles(self):
        code, out, _ = self.run_cli("--list-presets")
        self.assertEqual(code, 0)
        self.assertIn("mixed", out)
        self.assertEqual(PRESETS["mixed"]["roles"], PRESETS["committee"]["roles"])


class Wrapper(unittest.TestCase):
    """bin/swarm must route 'mixed' and forward the model flags, or agents can't reach the preset."""

    def setUp(self):
        loader = importlib.machinery.SourceFileLoader("swarm_wrapper", str(ROOT / "bin" / "swarm"))
        spec = importlib.util.spec_from_loader("swarm_wrapper", loader)
        self.mod = importlib.util.module_from_spec(spec)
        loader.exec_module(self.mod)

    def command_for(self, *argv, name="swarm"):
        seen = {}

        def fake_run(cmd, **kw):
            seen["cmd"] = cmd
            return SimpleNamespace(returncode=0)

        with patch.object(self.mod, "resolve_evoharness", return_value=["evoharness"]), \
                patch.object(self.mod.subprocess, "run", side_effect=fake_run), \
                patch.object(sys, "argv", [name]), \
                patch.object(sys, "stdin", SimpleNamespace(isatty=lambda: True)):
            self.assertEqual(self.mod.main(list(argv)), 0)
        return seen["cmd"]

    def flag(self, cmd, name):
        return cmd[cmd.index(name) + 1]

    def test_word_flag_and_alias_all_select_mixed(self):
        self.assertEqual(self.flag(self.command_for("mixed", "question"), "--preset"), "mixed")
        self.assertEqual(self.flag(self.command_for("--mixed", "question"), "--preset"), "mixed")
        self.assertEqual(self.flag(self.command_for("question", name="swarm-mixed"), "--preset"), "mixed")
        self.assertEqual(self.flag(self.command_for("question", name="eh-swarm-mixed"), "--preset"), "mixed")

    def test_model_list_flags_are_forwarded(self):
        cmd = self.command_for("mixed", "--models", ",".join(FOUR), "question")
        self.assertEqual(self.flag(cmd, "--models"), ",".join(FOUR))
        cmd = self.command_for("mixed", "--models-file", "/tmp/m.json", "question")
        self.assertEqual(self.flag(cmd, "--models-file"), "/tmp/m.json")

    def test_empty_models_is_forwarded(self):
        cmd = self.command_for("mixed", "--models", "", "question")
        self.assertEqual(self.flag(cmd, "--models"), "")

    def test_empty_models_file_is_forwarded(self):
        cmd = self.command_for("mixed", "--models-file", "", "question")
        self.assertEqual(self.flag(cmd, "--models-file"), "")

    def test_both_flags_are_forwarded_when_models_is_empty(self):
        cmd = self.command_for("mixed", "--models", "", "--models-file", "models.json", "question")
        self.assertEqual(self.flag(cmd, "--models"), "")
        self.assertEqual(self.flag(cmd, "--models-file"), "models.json")

    def test_both_flags_are_forwarded_when_models_file_is_empty(self):
        cmd = self.command_for("mixed", "--models", ",".join(FOUR), "--models-file", "", "question")
        self.assertEqual(self.flag(cmd, "--models"), ",".join(FOUR))
        self.assertEqual(self.flag(cmd, "--models-file"), "")

    def test_other_presets_are_unchanged(self):
        cmd = self.command_for("review", "question")
        self.assertEqual(self.flag(cmd, "--preset"), "committee")
        self.assertNotIn("--models", cmd)

    def test_the_alias_points_at_the_wrapper(self):
        alias = ROOT / "bin" / "swarm-mixed"
        self.assertTrue(alias.exists())
        if os.name != "nt":  # a Windows checkout without symlink support leaves a text stub, like the other aliases
            self.assertEqual(alias.resolve(), (ROOT / "bin" / "swarm").resolve())


if __name__ == "__main__":
    unittest.main()
