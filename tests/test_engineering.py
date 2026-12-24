import json
import sys
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import ValidationError

from plc_mcp.branding import DRAFT_HEADER, GENERATOR, TRADEMARK
from plc_mcp.engineering import EngineeringError, Project, build_project

ROOT = Path(__file__).resolve().parents[1]


class EngineeringTests(unittest.TestCase):
    def setUp(self):
        self.project = Project.model_validate_json(
            (ROOT / "samples/engineering/pump_status.json").read_text()
        )

    def test_program_and_hmi_outputs(self):
        files = build_project(self.project)
        self.assertIn("FUNCTION_BLOCK PumpStatus", files["abb.st"])
        self.assertIn('#PressureLow := #PressureKpa < DINT#300;', files["siemens.scl"])
        self.assertEqual(files["rockwell.st"],
                         f"{DRAFT_HEADER}\nPressureLow := PressureKpa < 300;\nInspectPump := PumpRunning AND PressureLow;\n")
        self.assertIn("InspectPump,BOOL,output", files["tags.csv"])
        view = json.loads(files["hmi.json"])
        self.assertEqual(view["widgets"][-1]["alarm_when"], "true")
        self.assertEqual(view["generated_by"], GENERATOR)
        self.assertTrue(all(TRADEMARK in value for value in files.values()))
        self.assertIn("pump-demo,inspect_pump,InspectPump,BOOL", files["hmi-bindings.csv"])

    def test_round_trip_for_each_supported_body(self):
        files = build_project(self.project)
        bodies = {
            "siemens": files["siemens.scl"].split("BEGIN\n", 1)[1].split("END_FUNCTION_BLOCK", 1)[0],
            "abb": "\n".join(line for line in files["abb.st"].splitlines() if ":=" in line),
            "rockwell": files["rockwell.st"],
        }
        for source, body in bodies.items():
            with self.subTest(source=source):
                self.assertEqual(build_project(self.project.model_copy(update={"source": source, "body": body})), files)

    def test_validation_does_not_emit_unsupported_logic(self):
        cases = {
            "#InspectPump := FB_Unknown();": "unsupported statement",
            "#InspectPump := #PressureLow;": "before use",
            "#InspectPump := #PressureKpa;": "requires BOOL",
            "#PressureKpa := DINT#1;": "Input or previously assigned",
            "#InspectPump := TRUE;\n#InspectPump := FALSE;": "Input or previously assigned",
            "#InspectPump := #PressureKpa < DINT#2147483648;": "signed DINT",
            "#PressureLow := FALSE;": "Outputs without",
        }
        for body, error in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(EngineeringError, error):
                build_project(self.project.model_copy(update={"body": body}))
        with self.assertRaisesRegex(EngineeringError, "H11"):
            build_project(self.project.model_copy(update={"name": "GuardDoor"}))

    def test_h11_recognizes_embedded_safety_names(self):
        for name in ("ESTOP1", "ESTOPReset", "M1estop", "WDT2", "LMIAlarm", "A2B_Switch",
                     "EStopPB", "eStop", "Emergency_Stop", "SafetyRelay2", "MyESTop"):
            with self.subTest(name=name), self.assertRaisesRegex(EngineeringError, "H11"):
                build_project(self.project.model_copy(update={"name": name}))
        for text in ("E\u2013STOP", "E  STOP", "E/STOP", "SAFE\x1cTORQUE", "EMG\u0301", "E\u017fTOP", "OVERHO\u0130ST",
                     "EMERGENCY_STOP", "E_STOP", "EMERGENCYSTOP", "EmergencyStop", "LOAD_MOMENT", "GuardDoor", "Guard-Door", "watch_dog", "F_DI",
                     "ENABLE_SWITCH", "ＥＭＧ stop", "非常停止", "過負荷", "ｲﾝﾀｰﾛｯｸ", "インターロック", "tombol darurat", "PENGAMAN_PINTU", "beban lebih motor"):
            for field in ("title", "unit"):
                project = self.project.model_dump()
                project["display"]["widgets"][0][field] = text
                with self.subTest(text=text, field=field), self.assertRaisesRegex(EngineeringError, "H11"):
                    build_project(Project.model_validate(project))
        for text in ("brake release", "limit switch", "SILO level", "reset", "conveyor run", "stop lamp"):
            project = self.project.model_dump()
            project["display"]["widgets"][0]["title"] = text
            with self.subTest(text=text):
                build_project(Project.model_validate(project))
        for name in ("TestOperation", "RequestOpen", "StorageLevel", "Pump2Run"):
            with self.subTest(name=name):
                build_project(self.project.model_copy(update={"name": name}))

    def test_identifiers_are_portable_to_every_target(self):
        for name in ("Tank__Level", "Tank_", "A" * 33):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                Project.model_validate({**self.project.model_dump(), "name": name})
        for name in ("MAX", "Adr", "GOTO", "Region", "TP", "R_TRIG", "Div", "TIME_OF_DAY", "OK"):
            with self.subTest(name=name), self.assertRaisesRegex(EngineeringError, "Reserved"):
                build_project(self.project.model_copy(update={"name": name}))
        for name in ("A" * 32, "Tank_1_Level"):
            build_project(Project.model_validate({**self.project.model_dump(), "name": name}))

    def test_schema_version_and_literals_are_strict(self):
        for version in (True, 1.0, "1", 2):
            with self.subTest(version=version), self.assertRaises(ValidationError):
                Project.model_validate({**self.project.model_dump(), "schema_version": version})
        for literal, error in (("9" * 5000, "signed DINT"), ("0" * 5000 + "7", None)):
            project = self.project.model_copy(update={"body": f"#InspectPump := #PressureKpa < {literal};"})
            if error:
                with self.assertRaisesRegex(EngineeringError, error):
                    build_project(project)
            else:
                self.assertIn("< 7;", build_project(project)["rockwell.st"])

    def test_cli_refuses_ambiguous_or_unreadable_json(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from plc_mcp.engineering import main

        sample = (ROOT / "samples/engineering/pump_status.json").read_bytes()
        duplicate = sample.rstrip()[:-1] + b', "body": "#InspectPump := TRUE;"}'
        with TemporaryDirectory() as temp:
            spec, output = Path(temp) / "spec.json", Path(temp) / "output"
            for data, message in ((duplicate, "Duplicate JSON key: body"), (b'\xff{}', "utf-8")):
                spec.write_bytes(data)
                stderr = StringIO()
                with (self.subTest(message=message), redirect_stderr(stderr), self.assertRaises(SystemExit) as error,
                      patch.object(sys, "argv", ["rosetta-engineering", str(spec), "--output", str(output)])):
                    main()
                self.assertEqual(error.exception.code, 2)
                self.assertIn(message, stderr.getvalue())
                self.assertFalse(output.exists())

    def test_hmi_requires_bound_bool_for_alarm(self):
        project = self.project.model_dump()
        project["display"]["widgets"][0]["alarm_when"] = "true"
        with self.assertRaisesRegex(EngineeringError, "Boolean alarm requires BOOL"):
            build_project(Project.model_validate(project))

    def test_empty_directory_is_not_overwritten(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from plc_mcp.engineering import main

        spec = ROOT / "samples/engineering/pump_status.json"
        with TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            with patch.object(sys, "argv", ["rosetta-engineering", str(spec), "--output", str(output)]):
                self.assertEqual(main(), 0)
                with self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, 2)
            self.assertTrue((output / "siemens.scl").is_file())


def _failed(result):
    # mcp 2.x renamed the camelCase result attributes of the 1.x client
    return result.is_error if hasattr(result, "is_error") else result.isError


def _structured(result):
    return (result.structured_content if hasattr(result, "structured_content")
            else result.structuredContent)


class EngineeringMcpTests(unittest.IsolatedAsyncioTestCase):
    async def test_engineering_tool_returns_artifacts(self):
        args = StdioServerParameters(command=sys.executable, args=["-m", "plc_mcp.server"],
                                     env={"PYTHONPATH": str(ROOT / "src")}, cwd=ROOT)
        async with stdio_client(args) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = await session.list_tools()
                self.assertEqual(len(tools.tools), 15)
                project = json.loads((ROOT / "samples/engineering/pump_status.json").read_text())
                progress = []

                async def collect(step, total, message):
                    progress.append((step, total, message))

                result = await session.call_tool(
                    "plc_build_engineering_project", {"project": project}, progress_callback=collect
                )
                self.assertFalse(_failed(result), result.content)
                self.assertIn("hmi.json", _structured(result))
                self.assertTrue(all(TRADEMARK in value for value in _structured(result).values()))
                self.assertEqual([step for step, _, _ in progress], [1, 2])
                self.assertTrue(all(message.startswith(TRADEMARK) for _, _, message in progress))
                project["body"] = "#InspectPump := FALSE;\n#InspectPump := TRUE;"
                invalid = await session.call_tool("plc_build_engineering_project", {"project": project})
                self.assertTrue(_failed(invalid))


    async def test_progress_transport_does_not_mask_results(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from plc_mcp.server import ToolError, branded_progress

        ctx = SimpleNamespace(report_progress=AsyncMock(side_effect=BrokenPipeError()))
        async with branded_progress(ctx, "Draft generation"):
            output = "artifact"
        self.assertEqual(output, "artifact")
        with self.assertRaisesRegex(ToolError, "original build error"):
            async with branded_progress(ctx, "Draft generation"):
                raise ValueError("original build error")
        self.assertEqual(ctx.report_progress.call_count, 4)

    async def test_legacy_mcp_artifacts_and_progress_are_branded(self):
        args = StdioServerParameters(
            command=sys.executable, args=["-m", "plc_mcp.server"],
            env={"PYTHONPATH": str(ROOT / "src")}, cwd=ROOT,
        )
        async with stdio_client(args) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                parsed = await session.call_tool("plc_parse_melsec", {"params": {
                    "program_id": "demo", "source": "0 LD X0\n1 OUT Y0\n2 END",
                }})
                self.assertFalse(_failed(parsed), parsed.content)
                progress = []

                async def collect(step, total, message):
                    progress.append((step, total, message))

                for tool, payload in (
                    ("plc_emit_st", {"program_id": "demo"}),
                    ("plc_emit_plcopen_xml", {"st_code": "PROGRAM Demo\nEND_PROGRAM"}),
                    ("plc_emit_scl", {"st_code": "PROGRAM Demo\nEND_PROGRAM"}),
                    ("plc_generate_report", {"program_id": "demo", "prepared_by": "Example engineer"}),
                ):
                    with self.subTest(tool=tool):
                        progress.clear()
                        result = await session.call_tool(tool, {"params": payload}, progress_callback=collect)
                        self.assertFalse(_failed(result), result.content)
                        self.assertIn(TRADEMARK, result.content[0].text)
                        self.assertEqual([step for step, _, _ in progress], [1, 2])
                        self.assertTrue(all(message.startswith(TRADEMARK) for _, _, message in progress))


if __name__ == "__main__":
    unittest.main()
