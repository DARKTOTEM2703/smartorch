"""Lo que toda herramienta del agente debe cumplir, sea cual sea. Una nueva queda cubierta al añadirla a T.TOOLS."""
import os
import sys
import tempfile
import unittest
import venv
from pathlib import Path
from unittest import mock

from smartorch.agent import execute, parsing, quality, snapshot
from smartorch.agent import tools as T
from smartorch.agent.state import RunState
from smartorch.core import effort, permissions
from smartorch.security import deps, runner, sast, yara_runner

ALL_SPECS = {s["function"]["name"]: s for plan in (True, False)
             for s in T.specs_for(plan=plan, explore=True, web=True, pentest=True, edits=True, agents=True, security=True)}
SPECS = list(ALL_SPECS.values())
CODE = "class Caja:\n    x = 1\n\n\ndef f():\n    return 1\n"
VALID = {"path": "a.py", "name": "f", "class_name": "Caja", "module": "a.py", "function": "f", "url": "http://127.0.0.1:9/",
         "target": "127.0.0.1", "query": "x", "command": "echo hola", "old": "f", "new": "g", "pattern": "f",
         "question": "q", "content": "y = 2\n", "old_text": "return 1", "new_text": "return 2",
         "new_code": "def f():\n    return 3", "assertions": ["f() == 1"], "title": "t", "id": "x", "todos": [], "agents": [],
         "replacements": [{"old_text": "return 1", "new_text": "return 2"}], "rule": "rule a { condition: true }",
         "patch": "*** Begin Patch\n*** Update File: a.py\n@@\n-    return 1\n+    return 2\n*** End Patch"}


def drain(gen):
    events = []
    while True:
        try:
            events.append(next(gen))
        except StopIteration as stop:
            return events, stop.value


class _Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-tools-"))
        (self.root / "a.py").write_text(CODE, encoding="utf-8")

    def state(self, **kw):
        options = {"approval": "ask", "plan": False, "web": True, "model": "m", **kw}
        st = RunState(root=self.root, sandbox=T.Sandbox(str(self.root)), eff=effort.get("normal"), **options)
        st.read_paths = {"a.py"}
        return st

    def args_for(self, name):
        params = ALL_SPECS[name]["function"]["parameters"]
        wanted = set(params.get("required", [])) | ({"path"} & set(params["properties"]))
        return {k: "nuevo.py" if name == "write_file" and k == "path" else VALID[k] for k in wanted}

    def execute(self, name, args, st=None, decision=True):
        with mock.patch.object(execute.registry, "wait", return_value=decision):
            return drain(execute._execute(st or self.state(), SPECS, name, args, None, 0))


class EveryTool(_Case):
    def fake(self, name):
        return mock.patch.dict(T.TOOLS, {name: mock.Mock(return_value=T.ToolOutcome(True, "ok"))})

    def test_is_offered_in_some_mode(self):
        self.assertEqual(set(T.TOOLS) - set(ALL_SPECS), set())

    def test_has_its_own_permission_group(self):
        known = permissions._READ | permissions._EDIT | permissions._BASH | permissions._WEB
        self.assertEqual(set(ALL_SPECS) - known, set())

    def test_permission_group_matches_what_it_does(self):
        for name in T.TOOLS:
            with self.subTest(name):
                if permissions.group_of(name) == "read":
                    self.assertFalse(T.is_mutating(name) or T.is_network(name))

    def test_whatever_changes_or_leaves_the_machine_asks_with_a_preview(self):
        for name in T.TOOLS:
            if not (T.is_mutating(name) or T.is_network(name)):
                continue
            with self.subTest(name), self.fake(name), mock.patch.object(execute, "_run_web", return_value=T.ToolOutcome(True, "")):
                events, _ = self.execute(name, self.args_for(name), decision=False)
                shown = next(e for e in events if e["type"] == "tool_call")
                self.assertTrue(shown["needs_approval"])
                self.assertTrue(shown["preview"].strip())
                T.TOOLS[name].assert_not_called()

    def test_deny_and_readonly_never_run_it(self):
        for name in T.TOOLS:
            if not T.is_mutating(name):
                continue
            for label, st, perm in (("readonly", self.state(approval="readonly"), "allow"), ("plan", self.state(plan=True), "allow"),
                                    ("deny", self.state(approval="auto"), "deny")):
                with self.subTest(name, mode=label), self.fake(name), mock.patch.object(permissions, "decide", return_value=perm):
                    _, result = self.execute(name, self.args_for(name), st)
                    self.assertFalse(result["ok"])
                    T.TOOLS[name].assert_not_called()

    def test_wrong_argument_types_are_explained_not_fatal(self):
        for name, spec in ALL_SPECS.items():
            for param in spec["function"]["parameters"]["properties"]:
                for bad in (5, "texto", ["a"], {"x": 1}, [{"a": 1}], [None], True):
                    args = parsing._clean_args(name, {**self.args_for(name), param: bad}, SPECS)
                    if not parsing.args_error(name, args, SPECS):
                        continue  # valor aceptable para ese parámetro
                    with self.subTest(name, param=param, value=bad):
                        _, result = self.execute(name, args)
                        self.assertFalse(result["ok"])
                        self.assertIn("argumentos inválidos", result["output"])

    def test_internal_crash_is_logged_and_reported(self):
        with mock.patch.dict(T.TOOLS, {"list_files": mock.Mock(side_effect=KeyError("clave"))}), \
             self.assertLogs("smartorch.agent.execute", "ERROR"):
            _, result = self.execute("list_files", {})
        self.assertIn("Error interno en list_files", result["output"])


class ArgumentConversion(unittest.TestCase):
    def clean(self, name, **args):
        return parsing._clean_args(name, args, SPECS)

    def test_unambiguous_values_are_converted(self):
        self.assertEqual(self.clean("read_file", path="a", start_line="10", end_line=20.0), {"path": "a", "start_line": 10, "end_line": 20})
        self.assertIs(self.clean("write_file", path="a", content="", overwrite="false")["overwrite"], False)
        self.assertEqual(self.clean("multi_replace", path="a", replacements='[{"old_text": "1", "new_text": 2}]')["replacements"],
                         [{"old_text": "1", "new_text": "2"}])

    def test_unknown_and_null_are_dropped(self):
        self.assertEqual(self.clean("run_tests", targeted=["x"]), {})
        self.assertEqual(self.clean("list_files", path=None), {})

    def test_missing_argument_is_named(self):
        self.assertEqual(parsing.args_error("edit_file", {"path": "a"}, SPECS), "falta old_text, new_text")


class EveryEdit(_Case):
    NAMES = ("edit_file", "multi_replace", "edit_function", "append_file", "add_to_class", "add_test", "replace_in_files",
             "apply_patch", "write_file")

    def snapshot_of_project(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def test_is_tracked_and_can_be_undone(self):
        before = self.snapshot_of_project()
        for name in self.NAMES:
            with self.subTest(name):
                args = self.args_for(name)
                if name == "add_to_class":
                    args["content"] = "def m(self):\n    return 2"
                if name == "replace_in_files":
                    args.pop("path")
                st = self.state()
                _, result = self.execute(name, args, st)
                self.assertTrue(result["ok"], result["output"])
                self.assertNotEqual(self.snapshot_of_project(), before)
                self.assertTrue(st.edited, "sin esto no se verifica con tests ni se guarda punto de deshacer")
                snapshot._rollback(st)
                self.assertEqual(self.snapshot_of_project(), before)

    def test_edit_that_breaks_syntax_says_so(self):
        _, result = self.execute("multi_replace", {"path": "a.py", "replacements": [{"old_text": "def f():", "new_text": "def f(:"}]})
        self.assertIn("Error de sintaxis", result["output"])


class RunningTests(_Case):
    def test_targeted_tests_follow_the_same_permission(self):
        (self.root / "tests").mkdir()
        (self.root / "tests" / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
        st = self.state()
        st.edited = {"a.py"}
        with mock.patch.object(permissions, "decide", return_value="deny"), mock.patch.object(T.subprocess, "run") as ran:
            events, must_fix = drain(quality._auto_verify(st, SPECS, [], None))
        ran.assert_not_called()
        self.assertFalse(must_fix)
        with mock.patch.object(execute.registry, "wait", return_value=True):
            events, _ = drain(quality._auto_verify(st, SPECS, [], None))
        shown = next(e for e in events if e["type"] == "tool_call")
        self.assertTrue(shown["needs_approval"])
        self.assertIn("test_a.py", shown["preview"])
        self.assertIs(st.last_tests_ok, True)

    def test_uses_the_project_environment(self):
        venv = self.root / ".venv"
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        python.parent.mkdir(parents=True)
        python.write_text("", encoding="utf-8")
        (venv / "pyvenv.cfg").write_text("", encoding="utf-8")
        (self.root / "test_a.py").write_text("", encoding="utf-8")
        self.assertEqual(T.detect_test_command(self.root)[:3], [str(python), "-m", "unittest"])
        (venv / "Lib" / "site-packages" / "pytest").mkdir(parents=True)
        self.assertEqual(T.detect_test_command(self.root)[:3], [str(python), "-m", "pytest"])

    def test_without_a_project_environment_uses_the_python_with_the_users_packages(self):
        (self.root / "test_a.py").write_text("", encoding="utf-8")
        with mock.patch.object(T.sys, "prefix", "/entorno/del/servidor"), mock.patch.object(T.sys, "_base_executable", "/usr/bin/python3", create=True):
            with mock.patch.object(T, "_has_pytest", return_value=True):
                self.assertEqual(T.detect_test_command(self.root)[0], "/usr/bin/python3")
            with mock.patch.object(T, "_has_pytest", return_value=False):  # sin pytest ahí, sirve el del servidor
                self.assertEqual(T.detect_test_command(self.root)[0], sys.executable)

    def test_the_servers_own_pytest_is_not_mistaken_for_the_users(self):
        # el servidor instalado arranca con sus librerías como directorio actual, y ahí hay un pytest
        env = self.root / "env"
        venv.create(env, with_pip=False)
        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        (self.root / "pytest.py").write_text("", encoding="utf-8")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        self.assertFalse(T._has_pytest(str(python)))

    def test_tests_that_could_not_run_are_neither_green_nor_red(self):
        (self.root / "test_a.py").write_text("def test_a():\n    assert False\n", encoding="utf-8")
        for cmd in ([sys.executable, "-m", "unittest", "discover", "-q"],
                    [sys.executable, "-c", "import sys; sys.exit(\"No module named pytest\")"], ["no-existe-este-programa"]):
            with self.subTest(cmd[1:3]), mock.patch.object(T, "detect_test_command", return_value=cmd):
                st = self.state()
                _, result = self.execute("run_tests", {}, st)
                self.assertTrue(result["output"].startswith(T.TESTS_NOT_RUN), result["output"])
                self.assertEqual((result["ok"], st.last_tests_ok, st.first_failure), (False, None, ""))


class ScannersNeverHideAFailure(unittest.TestCase):
    """Un analizador que falla debe decirlo: «sin hallazgos» significa que sí revisó."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="so-scan-")
        self.outputs = []

        def run(cmd, **_):
            self.cmd = cmd
            self.requirements = Path(cmd[cmd.index("-r") + 1]).read_text(encoding="utf-8") if "--no-deps" in cmd else ""
            code, out, err = self.outputs.pop(0)
            return mock.Mock(returncode=code, stdout=out, stderr=err)

        for p in (mock.patch.object(runner.shutil, "which", lambda name, path=None: f"/bin/{name}"),
                  mock.patch.object(runner.subprocess, "run", run)):
            p.start()
            self.addCleanup(p.stop)

    def write(self, name, text):
        Path(self.root, name).write_text(text, encoding="utf-8")

    def test_known_vulnerability_is_reported(self):
        self.write("requirements.txt", "# base\njinja2[i18n]==2.10 ; python_version > '3'\nflask>=2\n-e .\ngit+https://x/y\n")
        self.outputs = [(1, '{"dependencies": [{"name": "jinja2", "version": "2.10", "vulns": [{"id": "PYSEC-1", "fix_versions": ["2.11"]},'
                            ' {"id": "PYSEC-1", "fix_versions": ["2.11"]}]}], "fixes": []}', "")]
        text = deps.format_findings(deps.scan_python_deps(self.root))
        self.assertIn("1 vulnerabilidad(es)", text)
        self.assertIn("jinja2==2.10 PYSEC-1 → actualizar a 2.11", text)
        self.assertIn("No revisados, sin versión fija (==): flask", text)
        self.assertEqual(self.requirements, "jinja2==2.10")

    def test_audit_never_installs_what_the_project_asks_for(self):
        self.write("requirements.txt", "a==1\n")
        self.outputs = [(0, '{"dependencies": []}', "")]
        deps.scan_python_deps(self.root)
        self.assertIn("--disable-pip", self.cmd)
        self.assertNotIn(str(Path(self.root, "requirements.txt")), self.cmd)

    def test_failures_are_errors(self):
        self.write("package.json", "{}")
        self.write("requirements.txt", "a==1\n")
        for scan, output in ((deps.scan_python_deps, (1, "", "sin red")), (deps.scan_python_deps, (0, "[]", "")),
                             (deps.scan_npm_deps, (1, '{"error": {"summary": "falta lockfile"}}', "")), (deps.scan_npm_deps, (1, "{}", "")),
                             (sast.run_bandit, (2, "", "Traceback"))):
            with self.subTest(scan.__name__, output=output[1]):
                self.outputs = [output]
                self.assertTrue(scan(self.root)["error"])

    def test_without_pinned_versions_it_says_nothing_was_checked(self):
        self.assertIn("no hay requirements.txt", deps.scan_python_deps(self.root)["error"])
        self.write("requirements.txt", "flask>=2\n")
        self.assertIn("no fija versiones", deps.scan_python_deps(self.root)["error"])

    def test_files_bandit_could_not_read_are_mentioned(self):
        self.outputs = [(0, '{"results": [], "metrics": {}, "errors": [{"filename": "roto.py"}]}', "")]
        self.assertIn("roto.py", sast.format_findings(sast.run_bandit(self.root)))

    def test_yara_cli_failure_is_an_error(self):
        with mock.patch.object(yara_runner, "_has_yara_python", return_value=False), \
             mock.patch.object(yara_runner, "_has_yara_cli", return_value=True):
            self.outputs = [(1, "", "error: syntax error")]
            with self.assertRaises(ValueError):
                yara_runner.scan_with_rule("rule á {", self.root, is_text=True)
            self.outputs = [(0, "", ""), (1, "", "could not open file")]
            with self.assertRaises(RuntimeError):
                yara_runner.scan_with_rule("rule a { condition: true }", self.root, is_text=True)
            self.outputs = [(0, "", ""), (0, "a /x/y z.bin\n", "")]
            self.assertEqual(yara_runner.scan_with_rule("rule a { condition: true }", self.root, is_text=True)[0]["file"], "/x/y z.bin")

    def test_type_checker_missing_is_not_a_pass(self):
        self.write("a.py", "x = 1\n")
        with mock.patch.object(T.shutil, "which", return_value=None):
            self.assertFalse(T.diagnostics_exec(T.Sandbox(self.root), "a.py").ok)


if __name__ == "__main__":
    unittest.main()
