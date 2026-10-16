from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from cadair.oda import convert_dwg_to_dxf, convert_dxf_to_dwg

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional dependency in older installs
    load_dotenv = None


logger = logging.getLogger(__name__)

SERVER_INFO = {
    "name": "cadair-oda-converter",
    "version": "0.1.0",
}

TOOLS = [
    {
        "name": "dwg_to_dxf",
        "description": "Convert a DWG file to DXF using ODA File Converter.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "input_path": {"type": "string", "description": "Absolute or relative DWG input path."},
                "output_path": {"type": "string", "description": "Optional DXF output path."},
                "oda_path": {"type": "string", "description": "Optional ODA File Converter path."},
                "version": {"type": "string", "default": "ACAD2007"},
                "recursive": {"type": "boolean", "default": False},
                "timeout": {"type": "integer", "minimum": 1},
            },
            "required": ["input_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "dxf_to_dwg",
        "description": "Convert a DXF file to DWG using ODA File Converter.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "input_path": {"type": "string", "description": "Absolute or relative DXF input path."},
                "output_path": {"type": "string", "description": "Optional DWG output path."},
                "oda_path": {"type": "string", "description": "Optional ODA File Converter path."},
                "version": {"type": "string", "default": "ACAD2007"},
                "recursive": {"type": "boolean", "default": False},
                "timeout": {"type": "integer", "minimum": 1},
            },
            "required": ["input_path"],
            "additionalProperties": False,
        },
    },
]


def load_env_file(path: Path | None) -> None:
    if load_dotenv is None:
        return
    if path:
        load_dotenv(path)
    else:
        load_dotenv()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cadair-mcp",
        description="MCP stdio server for ODA-based DWG/DXF conversion.",
    )
    parser.add_argument("--env-file", type=Path, help="Load environment variables from this .env file")
    return parser


def resolve_oda_path(value: str | None) -> Path:
    oda_path = value or os.getenv("ODA_PATH")
    if not oda_path:
        raise ValueError("ODA path is required; pass oda_path or set ODA_PATH")
    return Path(oda_path).expanduser().resolve()


def result_content(payload: dict[str, Any]) -> list[dict[str, str]]:
    return [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}]


def tool_result(payload: dict[str, Any]) -> dict[str, Any]:
    return {"content": result_content(payload), "isError": False}


def tool_error(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def response_ok(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def response_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def convert_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    input_path = Path(arguments["input_path"]).expanduser().resolve()
    output_path = arguments.get("output_path")
    output_path_obj = Path(output_path).expanduser().resolve() if output_path else None
    oda_path = resolve_oda_path(arguments.get("oda_path"))
    version = arguments.get("version", "ACAD2007")
    recursive = bool(arguments.get("recursive", False))
    timeout = arguments.get("timeout")

    if name == "dwg_to_dxf":
        output = convert_dwg_to_dxf(input_path, output_path_obj, oda_path, version, recursive, timeout)
        target_format = "DXF"
    elif name == "dxf_to_dwg":
        output = convert_dxf_to_dwg(input_path, output_path_obj, oda_path, version, recursive, timeout)
        target_format = "DWG"
    else:
        raise ValueError(f"unknown tool: {name}")

    payload = {
        "ok": True,
        "tool": name,
        "input_path": str(input_path),
        "output_path": str(output),
        "format": target_format,
        "version": version,
        "recursive": recursive,
    }
    if timeout is not None:
        payload["timeout"] = timeout
    return tool_result(payload)


def handle_request(method: str, params: dict[str, Any] | None) -> dict[str, Any]:
    params = params or {}
    if method == "initialize":
        return {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        }
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not name:
            raise ValueError("tools/call requires name")
        return convert_tool(name, arguments)
    raise NotImplementedError(f"unsupported method: {method}")


def emit(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def run(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args([] if argv is None else argv)
    load_env_file(args.env_file)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    for raw_line in sys.stdin:
        raw_line = raw_line.strip()
        if not raw_line:
            continue

        try:
            request = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            emit(response_error(None, -32700, f"parse error: {exc}"))
            continue

        method = request.get("method")
        request_id = request.get("id")
        params = request.get("params")

        try:
            if method == "notifications/initialized":
                continue

            result = handle_request(method, params)
            if request_id is not None:
                emit(response_ok(request_id, result))
        except NotImplementedError as exc:
            if request_id is not None:
                emit(response_error(request_id, -32601, str(exc)))
        except Exception as exc:  # pragma: no cover - exercised through tests at function level
            logger.exception("MCP request failed: %s", exc)
            if method == "tools/call" and request_id is not None:
                emit(response_ok(request_id, tool_error(str(exc))))
            elif request_id is not None:
                emit(response_error(request_id, -32000, str(exc)))

    return 0


if __name__ == "__main__":
    raise SystemExit(run())
