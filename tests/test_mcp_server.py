from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cadair.mcp_server import handle_request, resolve_oda_path, run
from cadair.oda import convert_dxf_to_dwg


ROOT_DIR = Path(__file__).resolve().parents[1]


class TestMcpServer(unittest.TestCase):
    def test_initialize_response_has_tools_capability(self):
        result = handle_request("initialize", {"protocolVersion": "2024-11-05"})

        self.assertEqual(result["protocolVersion"], "2024-11-05")
        self.assertEqual(result["serverInfo"]["name"], "cadair-oda-converter")
        self.assertIn("tools", result["capabilities"])

    def test_tools_list_contains_both_directions(self):
        result = handle_request("tools/list", None)

        names = [tool["name"] for tool in result["tools"]]
        self.assertEqual(names, ["dwg_to_dxf", "dxf_to_dwg"])

    def test_resolve_oda_path_uses_env(self):
        with tempfile.TemporaryDirectory(dir=ROOT_DIR) as tmp_dir:
            oda_path = Path(tmp_dir) / "ODAFileConverter"
            oda_path.write_text("", encoding="utf-8")
            with patch.dict("os.environ", {"ODA_PATH": str(oda_path)}, clear=False):
                self.assertEqual(resolve_oda_path(None), oda_path.resolve())

    def test_run_loads_env_file_before_serving_requests(self):
        with tempfile.TemporaryDirectory(dir=ROOT_DIR) as tmp_dir:
            oda_path = Path(tmp_dir) / "ODAFileConverter"
            env_path = Path(tmp_dir) / ".env"
            oda_path.write_text("", encoding="utf-8")
            env_path.write_text(f"ODA_PATH={oda_path}\n", encoding="utf-8")
            request = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "dwg_to_dxf",
                        "arguments": {"input_path": str(Path(tmp_dir) / "missing.dwg")},
                    },
                }
            )

            with patch.dict("os.environ", {}, clear=True), patch("sys.stdin", [request + "\n"]), patch(
                "sys.stdout.write"
            ) as write, patch("sys.stdout.flush"), patch(
                "cadair.mcp_server.convert_dwg_to_dxf"
            ) as convert:
                run(["--env-file", str(env_path)])

        convert.assert_called_once()
        response = json.loads(write.call_args_list[0].args[0])
        self.assertFalse(response["result"]["isError"])

    def test_tools_call_uses_converter_and_returns_mcp_tool_result(self):
        with tempfile.TemporaryDirectory(dir=ROOT_DIR) as tmp_dir:
            input_path = Path(tmp_dir) / "sample.dwg"
            output_path = Path(tmp_dir) / "sample.dxf"
            oda_path = Path(tmp_dir) / "ODAFileConverter"
            input_path.write_text("", encoding="utf-8")
            oda_path.write_text("", encoding="utf-8")

            with patch("cadair.mcp_server.convert_dwg_to_dxf", return_value=output_path) as convert:
                result = handle_request(
                    "tools/call",
                    {
                        "name": "dwg_to_dxf",
                        "arguments": {
                            "input_path": str(input_path),
                            "output_path": str(output_path),
                            "oda_path": str(oda_path),
                            "version": "ACAD2018",
                            "recursive": True,
                            "timeout": 45,
                        },
                    },
                )

        convert.assert_called_once()
        self.assertFalse(result["isError"])
        payload = json.loads(result["content"][0]["text"])
        self.assertEqual(payload["output_path"], str(output_path))
        self.assertEqual(payload["format"], "DXF")
        self.assertEqual(payload["timeout"], 45)

    def test_dxf_to_dwg_delegates_to_generic_converter(self):
        with tempfile.TemporaryDirectory(dir=ROOT_DIR) as tmp_dir:
            input_path = Path(tmp_dir) / "sample.dxf"
            output_path = Path(tmp_dir) / "sample.dwg"
            oda_path = Path(tmp_dir) / "ODAFileConverter"
            input_path.write_text("", encoding="utf-8")
            oda_path.write_text("", encoding="utf-8")

            with patch("cadair.oda.convert_with_oda", return_value=output_path) as convert:
                result = convert_dxf_to_dwg(input_path, output_path, oda_path, version="ACAD2013")

        convert.assert_called_once()
        self.assertEqual(result, output_path)

    def test_run_returns_error_tool_result_for_missing_oda(self):
        request = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "dwg_to_dxf", "arguments": {"input_path": "missing.dwg"}},
            }
        )

        with patch.dict("os.environ", {}, clear=True), patch("sys.stdin", [request + "\n"]), patch(
            "sys.stdout.write"
        ) as write, patch("sys.stdout.flush"):
            exit_code = run()

        self.assertEqual(exit_code, 0)
        response = json.loads(write.call_args_list[0].args[0])
        self.assertEqual(response["id"], 2)
        self.assertTrue(response["result"]["isError"])
        self.assertIn("input file not found", response["result"]["content"][0]["text"])

    def test_unknown_method_returns_jsonrpc_error(self):
        request = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "prompts/list",
            }
        )

        with patch("sys.stdin", [request + "\n"]), patch("sys.stdout.write") as write, patch(
            "sys.stdout.flush"
        ):
            exit_code = run()

        self.assertEqual(exit_code, 0)
        response = json.loads(write.call_args_list[0].args[0])
        self.assertEqual(response["id"], 9)
        self.assertEqual(response["error"]["code"], -32601)
