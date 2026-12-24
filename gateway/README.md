# DummVinci PLC Gateway

PLC Gateway reads controller tags through its CLI, REST API, and MCP stdio
server. All three use the same configuration and adapters. Rosetta PLC
handles program exports and migration drafts offline.

| Controller | Adapter | Data |
| --- | --- | --- |
| Siemens SIMATIC | S7 TCP via python-snap7 | Variables in data blocks with absolute addressing. For optimized data blocks, use OPC UA if the CPU and project support it. |
| Siemens SIMATIC or ABB | OPC UA via asyncua | Nodes published by the controller or an OPC UA gateway. |
| ABB AC500 | Modbus TCP via pymodbus | Input and holding registers mapped by the PLC project. |
| Rockwell ControlLogix and CompactLogix | EtherNet/IP CIP via pycomm3 | Controller-scoped and program-scoped Logix tags. |

The Gateway opens a session and reads the requested aliases. To use those
readings as evidence, record the program revision and test conditions.
Use the PLC engineering toolchain to edit programs, simulate logic,
measure scan time, and deploy changes.

## Run the demo

Use Python 3.11 or later and uv. Run the commands from `gateway/`.

```sh
uv sync --locked
uv run plc-gateway --config config.demo.toml list
uv run plc-gateway --config config.demo.toml read siemens-demo running speed_rpm
uv run plc-gateway --config config.demo.toml api
```

Open the [OpenAPI reference](http://127.0.0.1:3000/docs) or run these
commands in another terminal.

```sh
curl -fsS http://127.0.0.1:3000/v1/controllers
curl -fsS http://127.0.0.1:3000/v1/read -H 'Content-Type: application/json' -d '{"controller":"abb-demo","tags":["pressure_bar"]}'
```

The demo returns `simulated: true`. Use `/health` to check the API process
and a tag read to verify the controller response.

## Configure MCP

Add this entry to the client's MCP configuration. Replace the paths with
absolute paths to the installation on the MCP host. On Windows, use
`.venv/Scripts/plc-gateway.exe`.

```json
{
  "mcpServers": {
    "dummvinci-plc-gateway": {
      "command": "/path/to/plc-gateway/.venv/bin/plc-gateway",
      "args": ["--config", "/path/to/plc-gateway/config.demo.toml", "mcp"]
    }
  }
}
```

Call `plc_list_controllers` to list controller IDs and aliases.
Call `plc_read_tags` with
`{"request":{"controller":"rockwell-demo","tags":["running","batch_count"]}}`
to read values.

## Connect a controller

1. Copy `config.example.toml` to `config.local.toml`. Keep the controller
   entries you need and set the addresses, routes, and aliases from the
   project. Run the Gateway on a host with access to the controller network.
2. Set the protocol parameters.
   - For **S7 TCP**, use the data block number, byte offset, and bit number
     for BOOL. Confirm the CPU configuration and read access with the PLC
     engineer.
   - For **Modbus TCP**, use zero-based PDU offsets. Confirm the unit ID,
     input or holding register table, and word order against the register map.
     The Gateway returns decoded register values. Apply project scaling in the
     consuming application.
   - For **OPC UA**, use node IDs from the server. Configure a read-only
     account with `username` and `password_env`. Set the client certificate,
     private key, and trusted server certificate in `security`.
     The secured mode uses `Basic256Sha256` and `SignAndEncrypt`.
     Use absolute certificate paths for MCP.
   - For **Logix CIP**, set the IP address and slot or the CIP route. Use tag
     names as declared in the project. The adapter reads tag metadata when
     opening a session. A `Program:` tag also triggers program metadata loading.
3. Run `uv run plc-gateway --config config.local.toml read CONTROLLER TAG`.
   For live REST access, set `PLC_GATEWAY_API_TOKEN` in the server environment
   and send the token in the `Authorization: Bearer <token>` header on
   `/v1/` requests. The API binds to loopback by default. Use HTTPS when
   clients connect from other hosts.

A client sends aliases. The server takes addresses, routes, node IDs, and
register numbers from the operator's configuration. Each request supports
up to 32 aliases. A process allows one active read per controller.
HTTP `502` indicates a session or read failure. HTTP `200` can contain both
successful and failed tags, so check `tags[].status`.

`completed_at` records when the Gateway completed the request, in UTC.
OPC UA can also provide `source_timestamp`. Tags in one response can come
from different PLC scans.

## ABB AC500 drive telemetry

The [PS5605-Drives example](examples/abb_ac500_vsd/README.md) shows how to
connect an ABB drive to an AC500 V3 controller and expose telemetry through
the Gateway. It includes an ST POU and a Modbus configuration for the AC500
telemetry buffer.

## Web HMI and SCADA

Start the API with `--hmi` and a Rosetta-generated manifest. Open `/hmi`
to view the configured aliases. SCADA clients can use `POST /v1/read`,
per-tag status, and source timestamps when available.
[HMI and SCADA playbook](../docs/ENGINEERING-AUTOMATION.md#configure-hmi-and-scada)

## Verification

```sh
uv run --locked pytest -q
```

Tests cover REST, HMI configuration, MCP stdio, and error responses.
Integration tests use local S7, Modbus TCP, and OPC UA servers. Rockwell
CIP tests use a mocked pycomm3 driver. Record the controller model,
firmware, and project revision during physical acceptance.
[Installation and bench guide](docs/ENGINEERING.md) ·
[IEC programming guide](docs/IEC-PROGRAMMING.md) ·
[Protocol evidence](docs/RND.md)

The Gateway is proprietary, for internal use at PTTS ([license](LICENSE)). Dependencies retain their
own licenses. Include the required notices if you redistribute bundled
dependencies such as asyncua or the native Snap7 library.
