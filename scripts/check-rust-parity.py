"""Compare the native engineering CLI and MCP tool with the Python reference."""

import argparse
import asyncio
import copy
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from plc_mcp.engineering import RESERVED, Project, build_project

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples/engineering/pump_status.json"


def wire(model):
    """Read SDK results by protocol field name. MCP SDK 1.x and 2.x name the attributes differently."""
    return model.model_dump(mode="json", by_alias=True)


def compile_json(binary, path):
    return subprocess.run([binary, "build", path], check=False, capture_output=True, text=True)


def check_cli(binary, project, artifacts):
    sources = {
        "abb": "\n".join(line for line in artifacts["abb.st"].splitlines() if ":=" in line),
        "siemens": project["body"],
        "rockwell": artifacts["rockwell.st"],
    }
    with tempfile.TemporaryDirectory() as temp:
        case = Path(temp) / "case.json"
        for source, body in sources.items():
            case.write_text(json.dumps({**project, "source": source, "body": body}))
            result = compile_json(binary, case)
            assert result.returncode == 0, result.stderr
            assert json.loads(result.stdout) == artifacts, source
        branded_body = "\ufeff" + artifacts["rockwell.st"].replace("\n", "\r\n")
        data = {**project, "source": "rockwell", "body": branded_body}
        case.write_text(json.dumps(data))
        result = compile_json(binary, case)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == artifacts
        assert build_project(Project.model_validate(data)) == artifacts

        expressions = [
            "#InspectPump := NOT #PumpRunning;",
            "#InspectPump := #PumpRunning XOR FALSE;",
            "#InspectPump := #PumpRunning = FALSE;",
            "#InspectPump := #PressureKpa >= DINT#-2147483648;",
            "#InspectPump := #PressureKpa <= DINT#2147483647;",
        ]
        expressions.append("\x1f#InspectPump := #PressureKpa >= " + "0" * 5000 + "7;\x1f")
        for body in expressions:
            data = {**project, "body": body}
            case.write_text(json.dumps(data))
            result = compile_json(binary, case)
            assert result.returncode == 0, result.stderr
            assert json.loads(result.stdout) == build_project(Project.model_validate(data))

        cases = [
            {**project, "body": "#InspectPump := #PressureLow;"},
            {**project, "body": "#InspectPump := (#PumpRunning);"},
            {**project, "body": "#InspectPump := #PressureKpa;"},
            {**project, "body": "#InspectPump := #PressureKpa <= DINT#2147483648;"},
            {**project, "name": "GuardDoor"},
            {**project, "schema_version": 1.0},
            {**project, "schema_version": True},
            {**project, "source": {"siemens": None}},
            {**project, "tags": [list(tag.values()) for tag in project["tags"]]},
            list(project.values()),
            *({**project, "name": name} for name in (
                *sorted(RESERVED), "Tank__Level", "Tank_", "ESTOP1", "ESTOPReset", "A2B_Switch",
                "INTERLOCKS", "EMERG_PB", "OverwindSwitch", "WATCHDOGTIMER")),
        ]
        invalid_alarm = copy.deepcopy(project)
        invalid_alarm["display"]["widgets"][0]["alarm_when"] = "false"
        cases.append(invalid_alarm)
        for rejected in cases:
            try:
                build_project(Project.model_validate(rejected))
            except ValueError:
                pass
            else:
                raise AssertionError("Python unexpectedly accepted the case")
            case.write_text(json.dumps(rejected))
            result = compile_json(binary, case)
            assert result.returncode == 2, (rejected, result)
            assert not result.stdout

        output = Path(temp) / "output"
        subprocess.run([binary, "build", SAMPLE, "--output", output], check=True)
        assert {path.name: path.read_text(encoding="utf-8")
                for path in output.iterdir()} == artifacts
        keep = output / "keep.txt"
        keep.write_text("keep")
        declined = subprocess.run([binary, "build", SAMPLE, "--output", output],
                                  check=False, capture_output=True)
        assert declined.returncode == 2 and keep.read_text() == "keep"


async def check_mcp(binary, project, artifacts):
    async with stdio_client(StdioServerParameters(command=str(binary), args=["mcp"])) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert len(tools) == 1
            tool = tools[0]
            assert tool.name == "plc_build_engineering_project" and wire(tool)["annotations"]["readOnlyHint"]
            assert "project" in wire(tool)["inputSchema"]["properties"]
            progress = []

            async def collect(step, total, message):
                progress.append((step, total, message))

            full = wire(await session.call_tool(tool.name, {"project": project}, progress_callback=collect))
            assert not full["isError"] and full["structuredContent"] == artifacts
            assert full["content"][0]["text"].startswith("DummVinci™ | Generated:")
            assert [step for step, _, _ in progress] == [1, 2]
            assert all(total == 2 and message.startswith("DummVinci™") for _, total, message in progress)
            assert all("DummVinci™" in value for value in full["structuredContent"].values())
            lean = wire(await session.call_tool(tool.name, {
                "project": project,
                "options": {"targets": ["siemens"], "include_hmi": False},
            }))
            assert not lean["isError"] and set(lean["structuredContent"]) == {"siemens.scl", "tags.csv"}
            assert "FUNCTION_BLOCK" not in lean["content"][0]["text"]
            text_result = wire(await session.call_tool(tool.name, {
                "project": project, "text_artifacts": True,
            }))
            assert json.loads(text_result["content"][0]["text"]) == artifacts
            progress.clear()
            refused = wire(await session.call_tool(tool.name, {
                "project": {**project, "body": "#InspectPump := #PressureLow;"},
            }, progress_callback=collect))
            assert progress[-1][2] == "DummVinci™ | Engineering build failed"
            assert refused["isError"] and refused["structuredContent"]["line"] == 1
            assert refused["structuredContent"]["code"] == "read_before_assignment"


def benchmark(binary, count):
    times = {"Rust": [], "Python": []}
    with tempfile.TemporaryDirectory() as temp:
        for index in range(count):
            for name in (("Rust", "Python") if index % 2 == 0 else ("Python", "Rust")):
                output = Path(temp) / f"{name}-{index}"
                command = ([binary, "build"] if name == "Rust"
                           else [sys.executable, "-m", "plc_mcp.engineering"])
                start = time.perf_counter()
                subprocess.run([*command, SAMPLE, "--output", output], check=True, capture_output=True)
                times[name].append((time.perf_counter() - start) * 1000)
    for name, durations in times.items():
        print(f"{name}: median {statistics.median(durations):.2f} ms per fresh process, n={count}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--benchmark", type=int, default=0, metavar="RUNS")
    args = parser.parse_args()
    binary = args.binary.resolve()
    project = json.loads(SAMPLE.read_text(encoding="utf-8"))
    artifacts = build_project(Project.model_validate(project))
    check_cli(binary, project, artifacts)
    asyncio.run(check_mcp(binary, project, artifacts))
    print("Rust/Python artifact parity and native MCP checks passed.")
    if args.benchmark > 0:
        benchmark(binary, args.benchmark)


if __name__ == "__main__":
    main()
