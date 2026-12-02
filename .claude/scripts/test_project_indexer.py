"""Unit tests for project_indexer.py."""
import tempfile
import unittest
from pathlib import Path
import project_indexer


class ProjectIndexerTests(unittest.TestCase):
    def test_scan_repository_and_render_index(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            src = root / "src"
            src.mkdir()
            (src / "engine.cpp").write_text(
                "namespace RowlEngine {\nclass EngineCore {\npublic:\n    void init();\n};\n}\n",
                encoding="utf-8",
            )
            (src / "model.cs").write_text(
                "namespace Editor;\npublic class ViewModel {\n}\n",
                encoding="utf-8",
            )
            (src / "script.py").write_text(
                "def process_data():\n    pass\n",
                encoding="utf-8",
            )

            data = project_indexer.scan_repository(root)
            self.assertEqual(data["total_files"], 3)
            self.assertGreater(data["total_lines"], 5)
            self.assertIn("src", data["areas"])

            sym_names = []
            for f in data["files"]:
                sym_names.extend(f["symbols"])
            self.assertIn("EngineCore", sym_names)
            self.assertIn("ViewModel", sym_names)
            self.assertIn("process_data", sym_names)

            md = project_indexer.render_markdown_index("TestProject", data)
            self.assertIn("# Testproject — Otomatik Kod İndeksi", md)
            self.assertIn("`src/engine.cpp`", md)
            self.assertIn("`EngineCore`", md)

    def test_resolve_project_root_isolation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            projects = root / "300-Projects"
            projects.mkdir()
            custom_proj = projects / "custom-app"
            custom_proj.mkdir()

            # Known project inside vault
            resolved = project_indexer.resolve_project_root("custom-app", vault=root)
            self.assertEqual(resolved, custom_proj.resolve())

            # Unknown project returns None
            unknown = project_indexer.resolve_project_root("non-existent-xyz", vault=root)
            self.assertIsNone(unknown)

    def test_extract_symbols_skips_commented_code(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            src_file = root / "service.cpp"
            src_file.write_text(
                "// class CommentedClass {\n"
                "/* struct CommentedStruct */\n"
                "class RealService {\n"
                "};\n",
                encoding="utf-8",
            )
            syms = project_indexer.extract_symbols(src_file)
            self.assertIn("RealService", syms)
            self.assertNotIn("CommentedClass", syms)
            self.assertNotIn("CommentedStruct", syms)

    def test_advanced_symbol_extraction(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            # C# record struct & readonly struct
            cs_file = root / "Types.cs"
            cs_file.write_text(
                "public record struct Transform2D(float X, float Y);\n"
                "public readonly struct Matrix4x4 {}\n"
                "public class Player {}\n",
                encoding="utf-8",
            )
            cs_syms = project_indexer.extract_symbols(cs_file)
            self.assertIn("Transform2D", cs_syms)
            self.assertIn("Matrix4x4", cs_syms)
            self.assertIn("Player", cs_syms)
            self.assertNotIn("struct", cs_syms)

            # Python async def and class methods
            py_file = root / "service.py"
            py_file.write_text(
                '"""\nclass IgnoredDocstring:\n    pass\n"""\n'
                "class AppService:\n"
                "    def sync_worker(self):\n"
                "        pass\n"
                "    async def async_worker(self):\n"
                "        pass\n",
                encoding="utf-8",
            )
            py_syms = project_indexer.extract_symbols(py_file)
            self.assertIn("AppService", py_syms)
            self.assertIn("sync_worker", py_syms)
            self.assertIn("async_worker", py_syms)
            self.assertNotIn("IgnoredDocstring", py_syms)

            # Rust async fn
            rs_file = root / "lib.rs"
            rs_file.write_text(
                "pub async fn start_server() -> Result<()> {}\n"
                "pub struct ServerConfig {}\n",
                encoding="utf-8",
            )
            rs_syms = project_indexer.extract_symbols(rs_file)
            self.assertIn("start_server", rs_syms)
            self.assertIn("ServerConfig", rs_syms)

            # Java / Kotlin / Swift
            java_file = root / "Item.java"
            java_file.write_text("public record Item(String id) {}\n", encoding="utf-8")
            self.assertIn("Item", project_indexer.extract_symbols(java_file))

            kt_file = root / "Task.kt"
            kt_file.write_text("fun executeJob() {}\n", encoding="utf-8")
            self.assertIn("executeJob", project_indexer.extract_symbols(kt_file))

            swift_file = root / "Game.swift"
            swift_file.write_text("struct GameSession {}\nactor StateManager {}\n", encoding="utf-8")
            swift_syms = project_indexer.extract_symbols(swift_file)
            self.assertIn("GameSession", swift_syms)
            self.assertIn("StateManager", swift_syms)

            # C / C++ C API and enum extraction
            c_file = root / "c_api.h"
            c_file.write_text(
                "typedef void* RowlEngineHandle;\n"
                "enum RenderMode { VSYNC, IMMEDIATE };\n"
                "ROWL_API RowlEngineHandle RowlEngine_Create(void);\n"
                "ROWL_API void RowlEngine_Destroy(RowlEngineHandle handle);\n",
                encoding="utf-8",
            )
            c_syms = project_indexer.extract_symbols(c_file)
            self.assertIn("RowlEngineHandle", c_syms)
            self.assertIn("RenderMode", c_syms)
            self.assertIn("RowlEngine_Create", c_syms)
            self.assertIn("RowlEngine_Destroy", c_syms)

            # Go receiver method extraction
            go_file = root / "server.go"
            go_file.write_text(
                "type Server struct {}\n"
                "func NewServer() *Server {}\n"
                "func (s *Server) Start() error {}\n",
                encoding="utf-8",
            )
            go_syms = project_indexer.extract_symbols(go_file)
            self.assertIn("Server", go_syms)
            self.assertIn("NewServer", go_syms)
            self.assertIn("Start", go_syms)

            # TypeScript const & arrow functions
            ts_file = root / "api.ts"
            ts_file.write_text(
                "export interface ApiResponse {}\n"
                "export const fetchData = async (url: string) => {}\n"
                "const helper = () => {}\n",
                encoding="utf-8",
            )
            ts_syms = project_indexer.extract_symbols(ts_file)
            self.assertIn("ApiResponse", ts_syms)
            self.assertIn("fetchData", ts_syms)
            self.assertIn("helper", ts_syms)

    def test_sanitize_project_name_path_traversal_protection(self):
        self.assertEqual(project_indexer.sanitize_project_name("../../etc/passwd"), "passwd")
        self.assertEqual(project_indexer.sanitize_project_name("..\\..\\malicious"), "malicious")
        self.assertEqual(project_indexer.sanitize_project_name("my-awesome-app"), "my-awesome-app")
        self.assertEqual(project_indexer.sanitize_project_name(""), "unnamed-project")

    def test_bootstrap_project_note_for_new_projects(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            projects_dir = root / "300-Projects"
            projects_dir.mkdir(parents=True)
            cmd_center = root / "🎯 100-Command-Center"
            cmd_center.mkdir(parents=True)
            dashboard = cmd_center / "Dashboard.md"
            dashboard.write_text("# Dashboard\n\n## 🚀 Aktif Projeler\n- [[Rowl-Engine]] — Rowl Engine\n", encoding="utf-8")

            scan_mock = {
                "root": "/home/kullanici/projects/CyberShield",
                "total_files": 12,
                "total_lines": 3500,
                "git_status": "temiz",
                "areas": {"api": 4, "ui": 8},
                "files": [{"path": "api/server.py"}, {"path": "ui/app.ts"}],
            }

            created_note = project_indexer.bootstrap_project_note_if_missing("Cyber-Shield", scan_mock, vault=root)
            self.assertIsNotNone(created_note)
            self.assertTrue(created_note.is_file())
            self.assertEqual(created_note.name, "Cyber-Shield.md")

            content = created_note.read_text(encoding="utf-8")
            self.assertIn("# Cyber Shield", content)
            self.assertIn("[[Cyber-Shield-Code-Index|Otomatik Kod İndeksi]]", content)
            self.assertIn("`api/`: 4 dosya", content)

            # Check Dashboard was automatically updated with the new project
            dash_content = dashboard.read_text(encoding="utf-8")
            self.assertIn("[[Cyber-Shield]]", dash_content)


    def test_scan_skips_build_variant_dirs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            src = root / "src"
            src.mkdir()
            (src / "engine.cpp").write_text(
                "namespace RowlEngine {\nclass EngineCore {\n};\n}\n",
                encoding="utf-8",
            )
            for junk in ("build", "build-benchmarks-local", "build_debug"):
                d = root / junk / "_deps"
                d.mkdir(parents=True)
                (d / "SDL_render.c").write_text(
                    "int sdl_internal_render(void) { return 0; }\n",
                    encoding="utf-8",
                )

            data = project_indexer.scan_repository(root)
            paths = [f["path"] for f in data["files"]]
            self.assertEqual(paths, ["src/engine.cpp"])
            self.assertNotIn("build", data["areas"])


if __name__ == "__main__":
    unittest.main()
