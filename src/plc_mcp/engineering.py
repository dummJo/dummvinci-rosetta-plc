"""Portable, cyclic, non-safety PLC logic and HMI contract generation."""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import unicodedata
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .analysis.semantics import _safety_category
from .branding import DRAFT_HEADER, GENERATOR

Vendor = Literal["abb", "siemens", "rockwell"]
# IEC 61131-3, CODESYS, and Logix refuse consecutive underscores. IEC and Logix also refuse a trailing one.
Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z](?:_?[A-Za-z0-9])*$", max_length=32)]
Alias = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
DataType = Literal["BOOL", "DINT"]
# IEC 61131-3 and SCL keywords, the ABB Automation Builder and CODESYS keyword list,
# and IEC standard function block names. rust/src/routine.rs holds the same list.
RESERVED = frozenset("""
    AND OR XOR NOT MOD TRUE FALSE IF THEN ELSE ELSIF END_IF CASE OF END_CASE
    FOR TO BY DO END_FOR WHILE END_WHILE REPEAT UNTIL END_REPEAT RETURN EXIT
    EN ENO BEGIN END PROGRAM END_PROGRAM FUNCTION END_FUNCTION FUNCTION_BLOCK
    END_FUNCTION_BLOCK VAR VAR_INPUT VAR_OUTPUT VAR_IN_OUT VAR_TEMP VAR_GLOBAL
    VAR_EXTERNAL END_VAR RETAIN NON_RETAIN CONSTANT ARRAY STRUCT END_STRUCT TYPE
    END_TYPE BOOL BYTE WORD DWORD LWORD INT DINT LINT UINT UDINT ULINT SINT USINT
    REAL LREAL TIME LTIME DATE STRING WSTRING TON TOF CTU CTD CTUD
    ABS ACOS ACTION ADD ADR ADRINST ANDN AND_THEN ANY ASIN AT ATAN BITADR BLOCK_DB
    BLOCK_FB BLOCK_FC BLOCK_SDB BLOCK_SFB BLOCK_SFC CAL CALC CALCN CHAR CONST
    CONTINUE COS COUNTER DATA_BLOCK DATE_AND_TIME DIV DT ELSEIF END_ACTION
    END_CONST END_DATA_BLOCK END_LABEL END_ORGANIZATION_BLOCK END_REGION EQ EXP
    EXPT F_TRIG GE GOTO GT INDEXOF INI JMP JMPC JMPCN LABEL LD LDN LE LN LOG LT
    MAX METHOD MIN MOVE MUL MUX NE NIL OK ORGANIZATION_BLOCK ORN OR_ELSE PARAMS
    PERSISTENT POINTER R READ_ONLY READ_WRITE REFERENCE REGION RET RETC RETCN ROL
    ROR RS R_TRIG S S5TIME SEL SHL SHR SIN SIZEOF SQRT SR ST STN SUB SUPER TAN
    THIS TIMER TIME_OF_DAY TOD TP TRUNC VAR_ACCESS VAR_CONFIG VAR_CONSTANT
    VAR_STAT VOID XORN
""".split())

ATOM = r"(?:DINT\#-?\d+|-?\d+|\#?[A-Za-z][A-Za-z0-9_]*)"
STATEMENT = re.compile(
    rf"(?P<target>\#?[A-Za-z][A-Za-z0-9_]*)\s*:=\s*"
    rf"(?:(?P<unary>NOT)\s+)?(?P<left>{ATOM})"
    rf"(?:\s*(?P<binary>\b(?:AND|OR|XOR)\b|<>|<=|>=|=|<|>)\s*(?P<right>{ATOM}))?\s*;",
    re.IGNORECASE | re.ASCII,
)
BOOLEAN = frozenset({"AND", "OR", "XOR"})
EQUALITY = frozenset({"=", "<>"})


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Tag(Contract):
    name: Identifier
    type: DataType
    role: Literal["input", "output", "temp"]


class Widget(Contract):
    tag: Identifier
    alias: Alias
    title: Label
    unit: Label | None = None
    alarm_when: Literal["true", "false"] | None = None


class Display(Contract):
    controller: Alias
    title: Label
    widgets: list[Widget] = Field(min_length=1, max_length=32)


class Project(Contract):
    schema_version: int = Field(ge=1, le=1)
    scope: Literal["standard_process"]
    name: Identifier
    source: Vendor
    tags: list[Tag] = Field(min_length=2, max_length=256)
    body: str = Field(min_length=1, max_length=32_768)
    display: Display | None = None


class EngineeringError(ValueError):
    pass


def safety_forms(text: str) -> list[str]:
    """Return the text, its NFKC form for full-width and half-width input, and ASCII word forms.

    Keep the unsplit word form for names such as A2B.
    """
    folded = unicodedata.normalize("NFKC", text)
    # Decompose accents so that they end a word instead of hiding its last letter.
    plain = unicodedata.normalize("NFKD", text.translate({0x0130: "i", 0x0131: "i"}))
    words = " ".join(re.findall(r"[A-Za-z0-9]+", plain))
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Za-z])(?=[0-9])|(?<=[0-9])(?=[A-Za-z])", " ", words)
    return [text, folded, words, split, re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", split)]


def collect_tags(project: Project) -> dict[str, Tag]:
    tags = {}
    names = [project.name, *(tag.name for tag in project.tags)]
    labels = [] if project.display is None else [
        project.display.title, project.display.controller,
        *(text for widget in project.display.widgets
          for text in (widget.title, widget.alias, widget.unit or "")),
    ]
    if _safety_category(*(form for text in names + labels for form in safety_forms(text))):
        raise EngineeringError("H11: safety-related scope requires the certified engineering workflow.")
    for name in names:
        if name.upper() in RESERVED:
            raise EngineeringError(f"Reserved identifier: {name}")
    for tag in project.tags:
        key = tag.name.casefold()
        if key in tags or key == project.name.casefold():
            raise EngineeringError(f"Conflicting identifier: {tag.name}")
        tags[key] = tag
    if not any(tag.role == "output" for tag in project.tags):
        raise EngineeringError("At least one output is required.")
    return tags


def resolve_symbol(text: str, source: Vendor, tags: dict[str, Tag]) -> Tag:
    if text.startswith("#") != (source == "siemens"):
        raise EngineeringError("Siemens symbols require #; ABB and Logix symbols use plain names.")
    tag = tags.get(text.lstrip("#").casefold())
    if tag is None:
        raise EngineeringError(f"Undeclared tag: {text}")
    return tag


def resolve_operand(
    text: str, source: Vendor, tags: dict[str, Tag], available: set[str],
) -> tuple[str | int | bool, DataType]:
    upper = text.upper()
    if upper in {"TRUE", "FALSE"}:
        return upper == "TRUE", "BOOL"
    if literal := re.fullmatch(r"(?:DINT#)?(-?)0*(\d+)", upper, re.ASCII):
        # Eleven digits exceed DINT. int() refuses very long text with an unrelated error.
        number = int(literal[1] + literal[2][:11])
        if not -(2**31) <= number < 2**31:
            raise EngineeringError("Literal must fit in signed DINT.")
        if source == "rockwell" and upper.startswith("DINT#"):
            raise EngineeringError("Logix DINT literals use plain decimal syntax in this profile.")
        return number, "DINT"
    tag = resolve_symbol(text, source, tags)
    if tag.name.casefold() not in available:
        raise EngineeringError(f"Tag must be assigned before use: {tag.name}")
    return tag.name, tag.type


def parse_body(project: Project, tags: dict[str, Tag]):
    available = {key for key, tag in tags.items() if tag.role == "input"}
    assigned = set()
    rules = []
    for line_no, line in enumerate(project.body.removeprefix("\ufeff").splitlines(), start=1):
        line = line.strip()
        if not line or (line_no == 1 and line == DRAFT_HEADER):
            continue
        match = STATEMENT.fullmatch(line)
        if not match:
            raise EngineeringError(f"Line {line_no}: unsupported statement; expected one simple assignment.")
        try:
            target = resolve_symbol(match["target"], project.source, tags)
            key = target.name.casefold()
            if target.role == "input" or key in assigned:
                raise EngineeringError(f"Input or previously assigned tag: {target.name}")
            left, result_type = resolve_operand(match["left"], project.source, tags, available)
            operator = (match["unary"] or match["binary"] or "").upper()
            right = None
            if match["unary"] and match["binary"]:
                raise EngineeringError("Use a separate temporary tag for a compound expression.")
            if operator == "NOT" and result_type != "BOOL":
                raise EngineeringError("NOT requires BOOL.")
            if match["binary"]:
                right, right_type = resolve_operand(match["right"], project.source, tags, available)
                if result_type != right_type:
                    raise EngineeringError("Operands must have matching types.")
                if operator in BOOLEAN and result_type != "BOOL":
                    raise EngineeringError(f"{operator} requires BOOL.")
                if operator not in BOOLEAN | EQUALITY and result_type != "DINT":
                    raise EngineeringError(f"{operator} requires DINT.")
                result_type = "BOOL"
            if target.type != result_type:
                raise EngineeringError(f"{target.name} requires {target.type}, got {result_type}.")
        except ValueError as exc:
            raise EngineeringError(f"Line {line_no}: {exc}") from None
        assigned.add(key)
        available.add(key)
        rules.append((target.name, left, operator, right))
    missing = [tag.name for key, tag in tags.items() if tag.role == "output" and key not in assigned]
    if missing:
        raise EngineeringError(f"Outputs without a cyclic assignment: {', '.join(missing)}")
    return rules


def render_operand(value: str | int | bool, vendor: Vendor) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value) if vendor == "rockwell" else f"DINT#{value}"
    return f"#{value}" if vendor == "siemens" else value


def render_body(rules, vendor: Vendor) -> str:
    lines = []
    for target, left, operator, right in rules:
        expression = render_operand(left, vendor)
        if operator == "NOT":
            expression = f"NOT {expression}"
        elif operator:
            expression = f"{expression} {operator} {render_operand(right, vendor)}"
        lines.append(f"{render_operand(target, vendor)} := {expression};")
    return "\n".join(lines) + "\n"


def render_block(project: Project, body: str, vendor: Vendor) -> str:
    name = f'"{project.name}"' if vendor == "siemens" else project.name
    lines = [f"FUNCTION_BLOCK {name}"]
    for role, section in (("input", "VAR_INPUT"), ("output", "VAR_OUTPUT"), ("temp", "VAR_TEMP")):
        declarations = [f"    {tag.name} : {tag.type};" for tag in project.tags if tag.role == role]
        if declarations:
            lines.extend([section, *declarations, "END_VAR"])
    if vendor == "siemens":
        lines.append("BEGIN")
    return "\n".join(lines) + "\n\n" + body + "END_FUNCTION_BLOCK\n"


def build_display(display: Display, tags: dict[str, Tag]) -> tuple[str, str]:
    widgets = []
    bindings = io.StringIO(newline="")
    rows = csv.writer(bindings, lineterminator="\n")
    rows.writerow(["controller", "alias", "program_tag", "type", "generated_by"])
    seen = set()
    for widget in display.widgets:
        tag = tags.get(widget.tag.casefold())
        if tag is None or tag.role == "temp":
            raise EngineeringError(f"HMI requires an exposed input/output tag: {widget.tag}")
        if widget.alias in seen:
            raise EngineeringError(f"Duplicate HMI alias: {widget.alias}")
        if widget.alarm_when and tag.type != "BOOL":
            raise EngineeringError(f"Boolean alarm requires BOOL: {tag.name}")
        seen.add(widget.alias)
        widgets.append(widget.model_dump(exclude={"tag"}, exclude_none=True))
        rows.writerow([display.controller, widget.alias, tag.name, tag.type, GENERATOR])
    manifest = {"schema_version": 1, "controller": display.controller,
                "title": display.title, "widgets": widgets, "generated_by": GENERATOR}
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", bindings.getvalue()


def build_project(project: Project) -> dict[str, str]:
    """Validate one typed routine body and produce deterministic draft files."""
    tags = collect_tags(project)
    rules = parse_body(project, tags)
    files = {}
    for vendor, extension in (("abb", "st"), ("siemens", "scl"), ("rockwell", "st")):
        body = render_body(rules, vendor)
        draft = body if vendor == "rockwell" else render_block(project, body, vendor)
        files[f"{vendor}.{extension}"] = f"{DRAFT_HEADER}\n{draft}"
    tag_list = io.StringIO(newline="")
    writer = csv.writer(tag_list, lineterminator="\n")
    writer.writerow(["name", "type", "role", "generated_by"])
    writer.writerows((tag.name, tag.type, tag.role, GENERATOR) for tag in project.tags)
    files["tags.csv"] = tag_list.getvalue()
    if project.display:
        files["hmi.json"], files["hmi-bindings.csv"] = build_display(project.display, tags)
    return files


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data = {}
    for key, value in pairs:
        if key in data:
            raise EngineeringError(f"Duplicate JSON key: {key}")
        data[key] = value
    return data


def load_project(path: Path) -> Project:
    text = path.read_text(encoding="utf-8")
    project = Project.model_validate_json(text)
    json.loads(text, object_pairs_hook=unique_keys)
    return project


def main() -> int:
    parser = argparse.ArgumentParser(description="Build draft PLC and HMI artifacts from a Rosetta project.")
    parser.add_argument("spec", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New directory for generated files")
    args = parser.parse_args()
    try:
        files = build_project(load_project(args.spec))
        args.output.mkdir()
        for name, content in files.items():
            (args.output / name).write_text(content, encoding="utf-8", newline="")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
