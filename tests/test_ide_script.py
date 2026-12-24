"""The ScriptEngine hand-off script, driven by a stand-in for the IDE. This
checks our logic and the call signatures we rely on, not a real IDE."""
from __future__ import annotations

import ast
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

from _util import run_module, sample

import plc_mcp.ide.codesys_import_build as script
from plc_mcp.build import build_programs
from plc_mcp.parsers.melsec import parse_melsec_il


class Task:
    def __init__(self, name):
        self.name, self.called = name, []
        self.pous = NS(add=self.called.append)


class App:
    """Compiles only what a task calls, as the CODESYS compiler does."""

    def __init__(self, existing=(), defects=(), has_config=True):
        self.objects = set(existing)
        self.defects = set(defects)
        self.tasks, self.messages, self.built = [], [], False
        self.config = NS(is_task_configuration=True,
                         create_task=self._task) if has_config else None

    def _task(self, name):
        self.tasks.append(Task(name))
        return self.tasks[-1]

    def create_task_configuration(self):
        self.config = NS(is_task_configuration=True, create_task=self._task)
        return self.config

    def get_children(self, recursive=False):
        assert recursive
        return [self.config] if self.config else []

    def find(self, name, recursive=False):
        return [name] if name in self.objects else []

    def import_xml(self, *, dataOrPath, reporter, import_folder_structure):
        assert Path(dataOrPath).is_file() and not reporter.aborting
        for name in ("PRG_P1", "GVL_IO"):
            obj = NS(get_name=lambda n=name: n)
            if name in self.objects:
                assert reporter.resolve_conflict(obj) == "SKIP"
            else:
                self.objects.add(name)
                reporter.added(obj)

    def build(self):
        self.built = True
        called = {p for t in self.tasks for p in t.called}
        for name in sorted(called & self.defects):
            self.messages.append(NS(
                severity=2, prefix="C", number=46, position_text="Line 3",
                text=f"Identifier in {name} not defined",
                object=NS(get_name=lambda n=name: n)))


class Engine:
    VersionUpdateFlags = NS(NoUpdates="NOUPD")
    ConflictResolve = NS(Skip="SKIP")

    def __init__(self, app):
        self.app, self.opened, self.saved = app, [], 0
        self.projects = NS(open=self._open)
        self.system = NS(
            get_message_categories=lambda active: ["compiler"],
            get_message_category_description=lambda c: "Build",
            get_message_objects=lambda c: list(app.messages),
            clear_messages=lambda c: app.messages.clear())

    def _open(self, path, primary, update_flags):
        assert primary and update_flags == "NOUPD"
        self.opened.append(path)
        return NS(active_application=self.app, save=self._save)

    def _save(self):
        self.saved += 1


def _run(app, d, src="0 LD X0\n1 OUT Y0", args=None):
    bundle = Path(d) / "bundle"
    build_programs([parse_melsec_il(src, name="P1")], project="demo",
                   output_dir=bundle)
    base, check = Path(d) / "base.project", Path(d) / "check.project"
    base.write_bytes(b"BASE")
    engine = Engine(app)
    old, script.__file__ = script.__file__, str(bundle / "ide/x.py")
    try:
        code = script.main(engine, args or [str(base), str(check)])
    finally:
        script.__file__ = old
    report = Path(str(check) + ".messages.json")
    assert base.read_bytes() == b"BASE"          # the original is untouched
    assert str(base) not in engine.opened
    return code, json.loads(report.read_text("utf-8")), engine


def test_clean_import_is_built_from_a_task():
    for has_config in (True, False):
        with tempfile.TemporaryDirectory() as d:
            app = App(has_config=has_config)
            code, rep, eng = _run(app, d)
            assert (code, rep["exit_code"], rep["error_count"]) == (0, 0, 0)
            assert [t.called for t in app.tasks] == [["PRG_P1"]]
            assert app.built and eng.saved == 1


def test_compile_errors_are_reported_with_their_object():
    with tempfile.TemporaryDirectory() as d:
        code, rep, _ = _run(App(defects=["PRG_P1"]), d)
        assert code == 2 and rep["error_count"] == 1
        msg = rep["messages"][0]
        assert msg["object"] == "PRG_P1" and msg["position"] == "Line 3"


def test_existing_objects_are_kept_and_stop_the_run():
    with tempfile.TemporaryDirectory() as d:
        app = App(existing=["PRG_P1"])
        code, rep, _ = _run(app, d)
        assert code == 3 and not app.built and rep["built"] is False
        assert rep["import"]["skipped"] == ["PRG_P1"]


def test_script_errors_reach_the_report():
    with tempfile.TemporaryDirectory() as d:
        code, rep, eng = _run(App(), d, src="[SYMBOLS]\nX0 E-STOP\n"
                              "[PROGRAM]\n0 LD X0\n1 OUT Y0")
        assert code == 1 and "holds no code" in rep["error"]
        assert eng.opened == []
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "check.project").write_bytes(b"KEEP")
        code, rep, _ = _run(App(), d)
        assert code == 1 and "already exists" in rep["error"]
        assert (Path(d) / "check.project").read_bytes() == b"KEEP"


def test_script_stays_offline_and_python2_compatible():
    text = Path(script.__file__).read_text("utf-8")
    tree = ast.parse(text)
    calls = {n.func.attr for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert not calls & {"login", "create_online_application", "download",
                        "start", "set_prepared_value", "force_prepared_values",
                        "create_boot_application"}, calls
    banned = (ast.JoinedStr, ast.AnnAssign, ast.AsyncFunctionDef, ast.Nonlocal,
              ast.NamedExpr)
    assert not [n for n in ast.walk(tree) if isinstance(n, banned)]
    assert "nonlocal" not in text and "pathlib" not in text.split('"""')[2]


def test_bundle_carries_the_script_for_scriptengine_ides_only():
    prog = parse_melsec_il(sample("process_excerpt.il"), name="P1")
    for target, expected in (("abb_ac500_v3", True), ("codesys_v35", True),
                             ("beckhoff_twincat3", False),
                             ("generic_plcopen", False)):
        with tempfile.TemporaryDirectory() as d:
            res = build_programs([prog], target=target, output_dir=d + "/o")
            assert ("ide/import_build.py" in res.manifest["outputs"]) \
                is expected, target
            assert ("import_build.py" in (Path(d) / "o/IMPORT.md"
                                          ).read_text()) is expected


if __name__ == "__main__":
    run_module(globals())
