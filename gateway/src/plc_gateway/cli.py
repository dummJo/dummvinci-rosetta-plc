"""Start the HTTP service, start MCP over stdio, or read tags from the shell."""

import argparse
import json
import logging
import os
import sys
import tomllib
from pathlib import Path

from pydantic import ValidationError

from .config import load_config
from .gateway import Gateway, GatewayError, ReadRequest


def main() -> int:
    parser = argparse.ArgumentParser(prog="plc-gateway")
    parser.add_argument("--config", type=Path, required=True, help="Operator-owned TOML configuration")
    commands = parser.add_subparsers(dest="command", required=True)
    api = commands.add_parser("api", help="Start the REST API")
    api.add_argument("--hmi", type=Path, help="Serve a generated HMI manifest at /hmi")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", default=3000, type=int, choices=range(1, 65536), metavar="PORT")
    commands.add_parser("mcp", help="Start the MCP stdio server")
    commands.add_parser("list", help="List configured PLCs and tag aliases")
    read = commands.add_parser("read", help="Read tag aliases from one PLC")
    read.add_argument("controller")
    read.add_argument("tags", nargs="+")
    args = parser.parse_args()

    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    try:
        gateway = Gateway(load_config(args.config))
        match args.command:
            case "api":
                import uvicorn

                from .hmi import HmiManifest
                from .rest import create_app

                hmi = HmiManifest.model_validate_json(args.hmi.read_bytes()) if args.hmi else None
                app = create_app(gateway, os.environ.get("PLC_GATEWAY_API_TOKEN"), hmi=hmi)
                uvicorn.run(app, host=args.host, port=args.port)
            case "mcp":
                from .mcp_service import create_server

                create_server(gateway).run(transport="stdio")
            case "list":
                data = [item.model_dump(mode="json") for item in gateway.list_controllers()]
                print(json.dumps(data, indent=2))
            case "read":
                result = gateway.read(ReadRequest(controller=args.controller, tags=args.tags))
                print(result.model_dump_json(indent=2))
                return int(any(item.error is not None for item in result.tags))
    except ValidationError as exc:
        print(exc.json(include_input=False, include_context=False, include_url=False), file=sys.stderr)
        return 2
    except (OSError, tomllib.TOMLDecodeError, ValueError, GatewayError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
