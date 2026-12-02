#!/usr/bin/env python3
"""Unit tests for code_syntax_worker.py."""
import ast
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import code_syntax_worker as csw


class CodeSyntaxWorkerCollectTests(unittest.TestCase):
    def test_collect_python_functions_and_classes(self):
        source = (
            "class SampleClass:\n"
            "    def method(self):\n"
            "        return 42\n"
            "\n"
            "async def async_fn():\n"
            "    pass\n"
        ).encode("utf-8")
        result = csw.collect(source, ".py")
        self.assertFalse(result["parser_has_errors"])
        decl_names = {d["name"] for d in result["declarations"]}
        self.assertIn("SampleClass", decl_names)
        self.assertIn("method", decl_names)
        self.assertIn("async_fn", decl_names)

        cls_decl = next(d for d in result["declarations"] if d["name"] == "SampleClass")
        self.assertTrue(cls_decl["class"])
        self.assertFalse(cls_decl["anonymous"])

    def test_collect_python_calls_and_owners(self):
        source = (
            "def outer():\n"
            "    helper()\n"
            "    obj.attr_call()\n"
        ).encode("utf-8")
        result = csw.collect(source, ".py")
        expressions = result["expressions"]
        self.assertEqual(len(expressions), 2)

        bare_call = next(e for e in expressions if e["name"] == "helper")
        self.assertTrue(bare_call["bare"])
        self.assertEqual(bare_call["owner"]["name"], "outer")

        attr_call = next(e for e in expressions if e["name"] == "attr_call")
        self.assertFalse(attr_call["bare"])
        self.assertEqual(attr_call["owner"]["name"], "outer")

    def test_collect_python_shadowed_call_is_not_bare(self):
        source = (
            "def run(shadowed_arg):\n"
            "    shadowed_arg()\n"
            "    local_var = 1\n"
            "    local_var()\n"
        ).encode("utf-8")
        result = csw.collect(source, ".py")
        for expr in result["expressions"]:
            self.assertFalse(expr["bare"])

    def test_collect_python_lambda_scope(self):
        source = (
            "def factory():\n"
            "    return lambda x: inner_call(x)\n"
        ).encode("utf-8")
        result = csw.collect(source, ".py")
        call = next(e for e in result["expressions"] if e["name"] == "inner_call")
        self.assertTrue(call["owner"]["anonymous"])
        self.assertEqual(call["owner"]["type"], "Lambda")

    def test_collect_python_decorated_function_start_line(self):
        source = (
            "@dec1\n"
            "@dec2\n"
            "def decorated():\n"
            "    pass\n"
        ).encode("utf-8")
        result = csw.collect(source, ".py")
        decl = next(d for d in result["declarations"] if d["name"] == "decorated")
        self.assertEqual(decl["start_line"], 1)
        self.assertEqual(decl["declaration_line"], 3)


class CodeSyntaxWorkerMainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "root"
        self.root.mkdir()

    def test_main_processes_manifest_and_writes_output(self):
        code_file = self.root / "module.py"
        code = b"def test_fn():\n    return helper()\n"
        code_file.write_bytes(code)
        sha = hashlib.sha256(code).hexdigest()

        manifest_file = self.root / "manifest.json"
        manifest_file.write_text(json.dumps({"module.py": sha}))

        output_file = self.root / "output.json"

        test_args = [
            "code_syntax_worker.py",
            "--root", str(self.root),
            "--manifest", str(manifest_file),
            "--output", str(output_file),
        ]
        with patch.object(sys, "argv", test_args):
            csw.main()

        self.assertTrue(output_file.exists())
        payload = json.loads(output_file.read_text())
        self.assertEqual(payload["schema"], 1)
        self.assertEqual(payload["root"], str(self.root.resolve()))
        self.assertIn("module.py", payload["sources"])
        self.assertEqual(payload["sources"]["module.py"]["sha256"], sha)
        self.assertFalse(payload["runtime_dispatch_verified"])
        self.assertIn("parser_versions", payload)

    def test_main_handles_shebang_file(self):
        script_file = self.root / "script_no_ext"
        code = b"#!/usr/bin/env python3\ndef main():\n    pass\n"
        script_file.write_bytes(code)
        sha = hashlib.sha256(code).hexdigest()

        manifest_file = self.root / "manifest.json"
        manifest_file.write_text(json.dumps({"script_no_ext": sha}))

        output_file = self.root / "output.json"
        test_args = [
            "code_syntax_worker.py",
            "--root", str(self.root),
            "--manifest", str(manifest_file),
            "--output", str(output_file),
        ]
        with patch.object(sys, "argv", test_args):
            csw.main()

        payload = json.loads(output_file.read_text())
        self.assertIn("script_no_ext", payload["sources"])
        self.assertEqual(payload["sources"]["script_no_ext"]["sha256"], sha)

    def test_main_ignores_unsupported_extensions(self):
        txt_file = self.root / "notes.txt"
        txt_file.write_text("plain text")
        manifest_file = self.root / "manifest.json"
        manifest_file.write_text(json.dumps({"notes.txt": "dummy"}))

        output_file = self.root / "output.json"
        test_args = [
            "code_syntax_worker.py",
            "--root", str(self.root),
            "--manifest", str(manifest_file),
            "--output", str(output_file),
        ]
        with patch.object(sys, "argv", test_args):
            csw.main()

        payload = json.loads(output_file.read_text())
        self.assertNotIn("notes.txt", payload["sources"])

    def test_main_rejects_symlink_source(self):
        real_file = self.root / "real.py"
        real_file.write_text("def run(): pass\n")
        link_file = self.root / "linked.py"
        link_file.symlink_to(real_file)

        manifest_file = self.root / "manifest.json"
        manifest_file.write_text(json.dumps({"linked.py": "dummy"}))

        output_file = self.root / "output.json"
        test_args = [
            "code_syntax_worker.py",
            "--root", str(self.root),
            "--manifest", str(manifest_file),
            "--output", str(output_file),
        ]
        with patch.object(sys, "argv", test_args):
            with self.assertRaisesRegex(ValueError, "unsafe-syntax-source"):
                csw.main()

    def test_main_rejects_escaped_source_path(self):
        manifest_file = self.root / "manifest.json"
        manifest_file.write_text(json.dumps({"../outside.py": "dummy"}))

        output_file = self.root / "output.json"
        test_args = [
            "code_syntax_worker.py",
            "--root", str(self.root),
            "--manifest", str(manifest_file),
            "--output", str(output_file),
        ]
        with patch.object(sys, "argv", test_args):
            with self.assertRaises(ValueError):
                csw.main()

    def test_main_rejects_changed_source_hash(self):
        py_file = self.root / "tampered.py"
        py_file.write_text("def run(): pass\n")

        manifest_file = self.root / "manifest.json"
        manifest_file.write_text(json.dumps({"tampered.py": "0" * 64}))

        output_file = self.root / "output.json"
        test_args = [
            "code_syntax_worker.py",
            "--root", str(self.root),
            "--manifest", str(manifest_file),
            "--output", str(output_file),
        ]
        with patch.object(sys, "argv", test_args):
            with self.assertRaisesRegex(ValueError, "syntax-source-changed"):
                csw.main()

    def test_main_handles_syntax_error_gracefully(self):
        py_file = self.root / "broken.py"
        code = b"def invalid_syntax(\n"
        py_file.write_bytes(code)
        sha = hashlib.sha256(code).hexdigest()

        manifest_file = self.root / "manifest.json"
        manifest_file.write_text(json.dumps({"broken.py": sha}))

        output_file = self.root / "output.json"
        test_args = [
            "code_syntax_worker.py",
            "--root", str(self.root),
            "--manifest", str(manifest_file),
            "--output", str(output_file),
        ]
        with patch.object(sys, "argv", test_args):
            csw.main()

        payload = json.loads(output_file.read_text())
        self.assertTrue(payload["sources"]["broken.py"]["parse_failed"])
        self.assertEqual(payload["sources"]["broken.py"]["declarations"], [])
        self.assertEqual(payload["sources"]["broken.py"]["expressions"], [])


if __name__ == "__main__":
    unittest.main()
