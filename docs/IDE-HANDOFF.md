# Handing a build to the vendor IDE

Rosetta stops at source files. The vendor IDE decides whether they import and compile. This page describes the shortest checked route per IDE, and who does which step.

**Status, 2026-12-24:** no route on this page has been run against a real IDE by this project. Statements about vendor tools come from the linked vendor or package documentation. Record IDE version, error count and warning count in `feature_list.json` when you run one.

Three rules hold for every route:

1. Work on a **copy** of the project. TIA Portal source generation and the CODESYS MCP write tool both overwrite objects with the same name.
2. If `MANIFEST.json` says `"code_emitted": false`, there is nothing to hand over. Read `EMISSION_REFUSED.md`.
3. Compile only. Login, download, start and force stay with the engineer at the machine.

## Which route

| IDE | Route | Needs |
|---|---|---|
| ABB Automation Builder 2.x | [ScriptEngine script](#codesys-family-scriptengine-script) or manual import | Scripting licence ([ABB help](https://help.plc.abb.com/AB270_en/68ff89bc54f8e0c6c16144d641ed54ac_2_en_us.html)) |
| CODESYS V3.5, Schneider Machine Expert | ScriptEngine script or manual import | |
| CODESYS V3.5.22.10 or higher | ScriptEngine script, or the vendor's MCP server | Professional Developer Edition for the MCP server ([datasheet](https://us.store.codesys.com/media/n98_media_assets/files/2101000023/2/CODESYS%20Development%20System%20MCP%20Server_en.pdf)) |
| CODESYS 4 | [Copy the text files into the project](#codesys-4-text-files) | Target `codesys_v4` |
| TwinCAT 3 | Manual PLCopen import | |
| TIA Portal V12 to V21.1 | [External source file](#tia-portal-external-source) | Target `siemens_tia` |
| TIA Portal V21, V21.1 | External source file, or the community `tiamcpserver` | Openness user group |

Automation Builder 2.9 is based on CODESYS 3.5 SP21 Patch 3 ([release notes](https://library.e.abb.com/public/fd57974bdd884d3f8e217c509f7b7ad7/)). That is below the minimum version of the CODESYS MCP server, so expect that server not to work there. This is our inference; we found no ABB statement.

## CODESYS family: ScriptEngine script

The bundle contains `ide/import_build.py`. It copies your base project, imports `plcopen/<project>.xml`, calls the main POUs from a task named `RosettaCheck`, builds, and saves every message.

```bat
start /b /wait "" "<IDE>.exe" --profile="<exact profile name>" --noUI --runscript="<bundle>\ide\import_build.py" --scriptargs:'"C:/work/base.project" "C:/work/check.project"'
```

`C:/work/check.project.messages.json` then holds the exit code, the import log and the compiler messages with object and position. Give that file to the assistant to work through the errors.

| Exit code | Meaning |
|---|---|
| 0 | Built, no errors |
| 2 | Built, with errors |
| 3 | Import incomplete, for example because an object already existed. Not built |
| 1 | The script failed; the reason is in the JSON file |

The task call matters. The compiler starts at the task configuration and skips POUs that nothing calls ([CODESYS forum](https://forge.codesys.com/forge/talk/Engineering/thread/a7e48eb7c5)). An import followed by a plain build can report 0 errors without having looked at the code.

## CODESYS MCP server

The vendor's server runs locally as `codesys-ide` over stdio ([documentation](https://content.helpme-codesys.com/en/CODESYS%20Development%20System%20MCP%20Server/)). Its published tool list has no PLCopen import, so an assistant works object by object from `st/`:

1. `open_project` on the copy
2. `create_or_replace_structured_text_object` for each file: `GVL_*.st` first, then segments, then `PRG_*.st`
3. `add_or_remove_program_call_in_task` for each POU listed under `main_pous` in `MANIFEST.json`
4. `check_for_errors` with a full compilation
5. `save_project`

Parameter names are not published. Read them from the server's own tool list. Leave its online tools denied, which is the default.

## CODESYS 4: text files

CODESYS 4 is a separate product, not the next CODESYS V3.5. A device project cannot move between the two ([CODESYS 4 help](https://content.helpme-codesys.com/en/CODESYS%204/)). It has no scripting interface, and its help describes no PLCopen import, so `ide/import_build.py` and `plcopen/` do not apply. A project is a folder with one text file per object, and that is what target `codesys_v4` writes:

| File in `codesys4/` | Object |
|---|---|
| `PRG_<program>.prg.st`, `PRG_<program>_S01.prg.st` | Program, segment |
| `GVL_IO.gvl`, `GVL_MEM.gvl`, `GVL_RETAIN.gvl` | Global variable lists |

1. Create a device project in CODESYS 4 and commit it to version control.
2. Copy the files into the `<application>.iecapp^` folder of the project.
3. `Libraries.json`: reference `Standard`, then run Resolve Libraries. The generated code calls `Standard.TON` and `Standard.R_TRIG`, because unqualified library access is off by default there.
4. `TaskConfiguration.json`: add each POU listed under `main_pous` in `MANIFEST.json` to `calls` of a cyclic task.
5. Compile in the IDE or on the command line. An assistant with shell access can run this command and read the errors, no vendor MCP server needed:

```bash
c4-cli bootapp compile --application Machine.fbsdev/App.iecapp
```

The controller needs runtime V3.5 SP19 or higher.

## TIA Portal: external source

Build with target `siemens_tia`. You get one `scl/FB_<program>.scl` per legacy program. The code is the same for every release.

1. External source files > Add new external file
2. Right-click the source > Generate blocks from source
3. Compile the PLC software. Generation does not check the source ([Siemens](https://docs.tia.siemens.cloud/r/en-us/v21.1/creating-and-managing-blocks/using-external-source-files-for-stl-and-scl/basics-of-using-external-source-files))
4. Call each FB from a cyclic OB with its own instance DB

### Releases V12 to V21.1

The text avoids everything we found to differ between releases:

| Difference | What the file does |
|---|---|
| Exports up to V14 SP1 write `OriginalPartName`, from V15 `InstructionName`. Before V15, a source with a pinned instruction version changed the whole program to that version ([V15 readme](https://cache.industry.siemens.com/dl/files/566/109752566/att_937283/v1/ReadMe_STEP7_WinCC_V15_enUS.pdf), p. 47) | Names no instruction version. `TON_TIME` uses the version set in the project |
| `R_TRIG` and `F_TRIG` exist on S7-1200 from firmware V4.0 (S7-1200 Easy Book, 03/2014) | Stores the last scan in a Bool |
| Reading `Q` or `ET` of a timer instance updates the timer ([V20 help, TON](https://docs.tia.siemens.cloud/r/en-us/v20/scl-s7-1200-s7-1500/timer-operations-s7-1200-s7-1500/ton-generate-on-delay-s7-1200-s7-1500)). A timer that resets itself would lose its one-scan pulse | Copies both outputs at the call, into `tT0_Q` and `tT0_ET`, and reads only those |
| V20 and V21.1 read Unicode sources with BOM. The Openness manuals for V15 and V16 mention ASCII only | Plain ASCII. UTF-8 with BOM only if a comment holds other characters |
| V21.1 rules for source files ask for `//` comments | Uses `//`, except for `(*TODO [H3] ...*)` beside an accumulator, which needs your decision anyway |

If your device comments are in Japanese or another non-ASCII script and the project is older than V20, set `"ide_version": "V16"` (your release) in the project config. The comments are then written as escapes such as `\u5165` and `IMPORT.md` says so.

What we know per release. "Seen" means a public source file or project from that release uses the construct. Nothing here was compiled by us.

| Release | Evidence | Check first |
|---|---|---|
| V12 | None. No source file from V12 was available | Import one small block before the rest |
| V13, V13 SP1, V14, V14 SP1 | Optimized-access attribute and `TON_TIME` instances seen in public source files | `TON_TIME` without a version, `VAR RETAIN`, typed constants such as `DINT#5` |
| V15, V15.1, V16 to V19 | `TON_TIME` instances seen in public source files (V15, V16) | `TON_TIME` without a version, `VAR RETAIN` |
| V20 | `VAR RETAIN`, encodings and comment style documented. A third-party project reports 0 errors for `TON_TIME` without a version on a CPU 1212C | S7-1200 G2 needs V20 or higher |
| V21, V21.1 | Same as V20 | |

MCP servers for TIA Portal are community or commercial products and cover recent releases only. We found none for V12 or V13; import by hand there. Search for "Openness MCP" and compare the supported release list with yours before you install one.

### Through Openness

The same steps through Openness are `ExternalSources.CreateFromFile`, `GenerateBlocksFromSource` and `ICompilable.Compile`.

### Community `tiamcpserver`

[`tiamcpserver`](https://www.nuget.org/packages/tiamcpserver) is an MIT-licensed community package, not a Siemens product. Version 4.8.0 supports V21 and V21.1. Start it with an explicit mode (`--access-mode read-write`), because its documents disagree on the default. For each FB:

1. `bind_project`, on the copy
2. `plc_write` with `create_block`. This creates an empty FB
3. `plc_read` with `get_block_content` and `format: "source"`, to get `contentHash`
4. A second, separate `plc_write` with `update_block_logic`, `format: "source"`, `expectedContentHash` and the content of the `.scl` file. Do a `dryRun` first
5. `compile_check`
6. `save_project`

It has no rollback, and an accepted import does not mean the block compiles.
