import json
import sys
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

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
                         "PressureLow := PressureKpa < 300;\nInspectPump := PumpRunning AND PressureLow;\n")
        self.assertIn("InspectPump,BOOL,output", files["tags.csv"])
        view = json.loads(files["hmi.json"])
        self.assertEqual(view["widgets"][-1]["alarm_when"], "true")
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


class EngineeringMcpTests(unittest.IsolatedAsyncioTestCase):
    async def test_engineering_tool_returns_artifacts(self):
        args = StdioServerParameters(command=sys.executable, args=["-m", "plc_mcp.server"],
                                     env={"PYTHONPATH": str(ROOT / "src")}, cwd=ROOT)
        async with stdio_client(args) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = await session.list_tools()
                self.assertEqual(len(tools.tools), 10)
                project = json.loads((ROOT / "samples/engineering/pump_status.json").read_text())
                result = await session.call_tool("plc_build_engineering_project", {"project": project})
                self.assertFalse(result.isError, result.content)
                self.assertIn("hmi.json", result.structuredContent)
                project["body"] = "#InspectPump := FALSE;\n#InspectPump := TRUE;"
                invalid = await session.call_tool("plc_build_engineering_project", {"project": project})
                self.assertTrue(invalid.isError)


if __name__ == "__main__":
    unittest.main()
