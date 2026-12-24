# -*- coding: utf-8 -*-
"""Import a rosetta-plc bundle into a COPY of a project, build it, and save
every compiler message as JSON.

Runs inside the ScriptEngine of a CODESYS V3.5 based IDE (CODESYS, ABB
Automation Builder, Schneider Machine Expert): IronPython 2.7, so no
f-strings and no pathlib. One command line, from a Windows command prompt:

  start /b /wait "" "<IDE>.exe" --profile="<exact profile name>" --noUI
    --runscript="<bundle>\\ide\\import_build.py"
    --scriptargs:'"C:/work/base.project" "C:/work/check.project"'

Use forward slashes in --scriptargs: the vendor's own example shows
backslashes being dropped (CODESYS help, "Command Line Interface").

base.project  existing project with your PLC and one application
check.project new file; the script stops if it already exists

It never logs in, downloads, forces or starts anything on a PLC, and it
never replaces an object that is already in the project.

Exit code: 0 build without errors, 2 build errors, 3 import incomplete,
1 script error. An exit code of 0 is compile evidence only. It says nothing
about I/O wiring, timing or process behaviour.

API used (ScriptEngine reference, content.helpme-codesys.com/en/
ScriptingEngine): ScriptProjects.open, ScriptObject.import_xml,
ScriptTaskConfigObject.create_task, ScriptPouObjectCollection.add,
ScriptApplication.build, ScriptSystem.get_message_objects.
"""
from __future__ import print_function

import io
import json
import os
import shutil
import sys

TASK = "RosettaCheck"
# Severity flags of ScriptSystem.get_message_objects
FATAL, ERROR, WARNING = 1, 2, 4


class Reporter(object):
    """ImportReporter callbacks; everything is recorded, nothing replaced."""

    def __init__(self, conflict_resolve):
        self.skip = conflict_resolve.Skip
        self.log = {"added": [], "replaced": [], "skipped": [],
                    "errors": [], "warnings": []}

    @property
    def aborting(self):
        return False

    def error(self, message):
        self.log["errors"].append(_text(message))

    def warning(self, message):
        self.log["warnings"].append(_text(message))

    def resolve_conflict(self, obj):
        self.log["skipped"].append(_name(obj))
        return self.skip

    def added(self, obj):
        self.log["added"].append(_name(obj))

    def replaced(self, obj):
        self.log["replaced"].append(_name(obj))

    def skipped(self, name):
        self.log["skipped"].append(_text(name))


def _text(value):
    return value if value is None else u"%s" % (value,)


def _name(obj):
    try:
        return _text(obj.get_name())
    except Exception:
        return _text(obj)


def _messages(system):
    """All categories: OEM IDEs add their own, so none is hard-coded."""
    found = []
    for category in system.get_message_categories(True):
        try:
            label = _text(system.get_message_category_description(category))
        except Exception:
            label = _text(category)
        for m in system.get_message_objects(category):
            found.append({
                "category": label, "severity": int(m.severity),
                "number": "%s%s" % (m.prefix or "", m.number or ""),
                "text": _text(m.text),
                "object": _name(m.object) if m.object else None,
                "position": _text(m.position_text)})
    return found


def _call_from_task(app, pous):
    """The compiler starts at the task configuration. A POU no task calls is
    not compiled, and the build would report 0 errors for it."""
    config = [o for o in app.get_children(True) if o.is_task_configuration]
    config = config[0] if config else app.create_task_configuration()
    task = config.create_task(TASK)
    for name in pous:
        task.pous.add(name)


def run(engine, base, check, bundle):
    """Returns (exit code, report dict)."""
    with io.open(os.path.join(bundle, "MANIFEST.json"),
                 encoding="utf-8") as f:
        manifest = json.load(f)
    if not manifest.get("code_emitted"):
        raise ValueError("this bundle holds no code: " +
                         json.dumps(manifest.get("refused")))
    if os.path.exists(check):
        raise ValueError("%s already exists; choose a new file" % check)
    xml = os.path.join(bundle, "plcopen", manifest["project"] + ".xml")
    shutil.copyfile(base, check)
    project = engine.projects.open(
        check, primary=True,
        update_flags=engine.VersionUpdateFlags.NoUpdates)
    app = project.active_application
    if app is None:
        raise ValueError("%s has no active application" % base)

    reporter = Reporter(engine.ConflictResolve)
    app.import_xml(dataOrPath=xml, reporter=reporter,
                   import_folder_structure=False)
    expected = manifest["main_pous"]
    missing = [n for n in expected if not app.find(n, True)]
    report = {"project": manifest["project"], "target": manifest["target"],
              "check_project": check, "import": reporter.log,
              "missing_pous": missing, "built": False, "messages": []}
    log = reporter.log
    if missing or log["errors"] or log["skipped"]:
        report["messages"] = _messages(engine.system)
        project.save()
        return 3, report
    _call_from_task(app, expected)
    for category in engine.system.get_message_categories(True):
        engine.system.clear_messages(category)
    app.build()
    report["built"] = True
    report["messages"] = _messages(engine.system)
    project.save()
    bad = [m for m in report["messages"]
           if m["severity"] in (FATAL, ERROR)]
    report["error_count"] = len(bad)
    report["warning_count"] = len(
        [m for m in report["messages"] if m["severity"] == WARNING])
    return (2 if bad else 0), report


def main(engine, args):
    if len(args) != 2:
        print("usage: import_build.py <base.project> <check.project>")
        return 1
    bundle = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    base, check = [os.path.abspath(a) for a in args]
    try:
        code, report = run(engine, base, check, bundle)
    except Exception as e:     # the IDE hides tracebacks with --noUI
        code, report = 1, {"error": u"%s: %s" % (type(e).__name__, e)}
    report["exit_code"] = code
    out = check + ".messages.json"
    with io.open(out, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(report, indent=2, sort_keys=True))
    print("exit code %d, report: %s" % (code, out))
    return code


if __name__ == "__main__":
    import scriptengine
    scriptengine.system.exit(main(scriptengine, sys.argv[1:]))
