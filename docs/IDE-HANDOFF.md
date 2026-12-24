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
| TwinCAT 3 | Manual PLCopen import | |
| TIA Portal | [External source file](#tia-portal-external-source) | Target `siemens_tia` |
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

## TIA Portal: external source

Build with target `siemens_tia`. You get one `scl/FB_<program>.scl` per legacy program, in UTF-8 with BOM.

1. External source files > Add new external file
2. Right-click the source > Generate blocks from source
3. Compile the PLC software. Generation does not check the source ([Siemens](https://docs.tia.siemens.cloud/r/en-us/v21.1/creating-and-managing-blocks/using-external-source-files-for-stl-and-scl/basics-of-using-external-source-files))
4. Call each FB from a cyclic OB with its own instance DB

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
