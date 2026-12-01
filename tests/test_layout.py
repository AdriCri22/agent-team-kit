"""El estado del orquestador puede vivir en una subcarpeta (`.agent-team.json`).

Los mismos casos se ejecutan en los dos diseños: clásico (todo en la raíz del repo) y con
`.agent-team.json` + `knowledge/`. Las rutas que se escriben dentro de un packet son siempre
relativas a la raíz del repo; el write set no cambia.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "agents" / "tools"))
import authz  # noqa: E402
import session  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
ORCH = ROOT / "agents" / "tools" / "orch.py"
BOARD = ROOT / "agents" / "tools" / "board.py"


class LayoutCase:
    STATE = ""  # subcarpeta de estado; "" = clásico
    PREFIXED = False  # los datos históricos usan rutas sin prefijo; True prueba la forma tolerada

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = pathlib.Path(self._tmp.name)
        self.state = self.repo / self.STATE if self.STATE else self.repo
        self.prefix = f"{self.STATE}/" if self.STATE else ""
        if self.STATE:
            (self.repo / ".agent-team.json").write_text(json.dumps({"state": self.STATE}), encoding="utf-8")
        for folder in ("docs/planning/tasks", "packets", "tickets", "specs", "memory"):
            (self.state / folder).mkdir(parents=True)
        ref = self.prefix if self.PREFIXED else ""
        spec = f"{ref}specs/f.spec.yaml"
        (self.state / "specs" / "f.spec.yaml").write_text(
            yaml.safe_dump({"status": "approved", "approved_by": ["product-owner"]}), encoding="utf-8"
        )
        task = {"task": "T-01", "title": "Tarea", "spec": spec, "owner": "backend-engineer",
                "status": "todo", "wave": 1, "deps": [], "packet": f"{ref}packets/T-01.json",
                "signatures_required": ["qa-lead"], "signatures": {"qa-lead": None}}
        (self.state / "board.json").write_text(
            json.dumps({"_doc": "x", "updated_at": "2026-01-01", "progress": "", "tasks": [task]}),
            encoding="utf-8",
        )
        (self.state / "docs" / "planning" / "tasks" / "T-01.yaml").write_text(
            yaml.safe_dump({
                "task": "T-01", "title": "Tarea", "spec": spec, "owner": "backend-engineer",
                "surface": {"write": ["db/migrations/**"]}, "categories": {"data-model": "write"},
                "gates": [{"name": "noop", "command": "python3 -c \"print('ok')\""}],
            }),
            encoding="utf-8",
        )

    def orch(self, *args: str, cwd: pathlib.Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(ORCH), "--root", str(self.repo), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=str(cwd or self.repo), env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )

    def test_board_list_and_default_board_in_state_root(self) -> None:
        result = self.orch("board", "list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("T-01", result.stdout)

    def test_board_add_writes_repo_relative_packet(self) -> None:
        result = self.orch("board", "add", "T-02", "--title", "otra", "--spec",
                           "specs/f.spec.yaml", "--owner", "backend-engineer", "--wave", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        board = json.loads((self.state / "board.json").read_text(encoding="utf-8"))
        self.assertEqual(board["tasks"][-1]["packet"], "packets/T-02.json")

    def test_packet_new_paths_are_repo_relative(self) -> None:
        result = self.orch("packet", "new", "T-01")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        packet = json.loads((self.state / "packets" / "T-01.json").read_text(encoding="utf-8"))
        must = packet["read"]["must"]
        self.assertIn(f"{self.prefix}memory/backend-engineer.yaml", must)
        self.assertIn(f"{self.prefix}docs/planning/tasks/T-01.yaml", must)
        self.assertIn(f"{self.prefix}docs/planning/tasks/_common.yaml", must)
        self.assertIn(f"{self.prefix}specs/f.spec.yaml", must)  # el worker lee desde la raíz del repo
        self.assertEqual(packet["write"], ["db/migrations/**"])
        if not self.STATE:
            self.assertFalse((self.repo / "knowledge").exists())

    def test_ready_uses_state_root_and_default_lots(self) -> None:
        self.assertEqual(self.orch("packet", "new", "T-01").returncode, 0)
        rows = json.loads(self.orch("ready", "--json").stdout)["tasks"]
        self.assertTrue(rows[0]["ready"], rows)
        lots = {"lanes": {"backend": [{"id": "L-1", "title": "uno", "tasks": ["T-01"]}]}}
        (self.state / "docs" / "planning" / "lots.yaml").write_text(yaml.safe_dump(lots), encoding="utf-8")
        lanes = json.loads(self.orch("ready", "--json").stdout)["lanes"]
        self.assertEqual(lanes["backend"]["lot"], "L-1")
        self.assertEqual(lanes["backend"]["state"], "listo")

    def test_tickets_list(self) -> None:
        result = self.orch("ticket", "new", "UI-100", "--title", "Rota", "--severity", "S3",
                           "--spec", "specs/f.spec.yaml", "--what", "algo")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(list((self.state / "tickets").glob("UI-100-*.yaml")))
        listed = self.orch("tickets", "list", "--open")
        self.assertIn("UI-100", listed.stdout)

    def test_gates_read_the_packet_from_state_and_run_in_repo_root(self) -> None:
        self.orch("packet", "new", "T-01")
        result = self.orch("gates", "T-01")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_board_lint_resolves_packet_against_repo_root(self) -> None:
        self.orch("packet", "new", "T-01")
        packet = self.state / "packets" / "T-01.json"
        data = json.loads(packet.read_text(encoding="utf-8"))
        data.update({"role": "backend-engineer"})
        packet.write_text(json.dumps(data), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(BOARD), "lint", "--board", str(self.state / "board.json")],
            capture_output=True, text=True, encoding="utf-8", cwd=str(self.repo),
        )
        self.assertNotIn("no encuentro", result.stdout + result.stderr, result.stdout + result.stderr)
        self.assertNotIn("especificación", result.stdout + result.stderr, result.stdout + result.stderr)

    def test_authz_state_paths_follow_the_layout(self) -> None:
        patterns = authz.materialized_paths("spec", self.repo)
        self.assertEqual(patterns, [f"{self.prefix}specs/**"])
        self.assertEqual(authz.materialized_paths("product-code", self.repo), [])
        self.assertEqual(authz.permission_errors(
            {"categories": {"spec": "read"}}, "backend-engineer"), [])

    def test_session_spec_path_resolves_against_state_root(self) -> None:
        old = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, old)
        got = session.spec_path("specs/f.spec.yaml")
        self.assertEqual(got, (self.state / "specs" / "f.spec.yaml").resolve())
        got = session.spec_path(f"{self.prefix}specs/f.spec.yaml")
        self.assertEqual(got, (self.state / "specs" / "f.spec.yaml").resolve())

    def test_worktree_is_created_under_repo_root(self) -> None:
        git = lambda *a: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                        cwd=str(self.repo), capture_output=True, text=True)
        git("init", "-q", "-b", "main")
        git("add", "-A")
        self.assertEqual(git("commit", "-q", "-m", "x").returncode, 0)
        result = self.orch("worktree", "add", "T-01", "--branch", "feat/t-01")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.repo / ".orchestrator" / "worktrees" / "T-01").is_dir())
        self.assertFalse((self.state / ".orchestrator").exists() and bool(self.STATE))


class ClassicLayout(LayoutCase, unittest.TestCase):
    STATE = ""


class KnowledgeLayout(LayoutCase, unittest.TestCase):
    STATE = "knowledge"

    def test_root_without_board_or_docs_at_top_level_is_accepted(self) -> None:
        self.assertFalse((self.repo / "board.json").exists())
        self.assertFalse((self.repo / "docs").exists())
        self.assertEqual(self.orch("board", "list").returncode, 0)

    def test_state_must_stay_inside_the_repo(self) -> None:
        (self.repo / ".agent-team.json").write_text(json.dumps({"state": "../fuera"}), encoding="utf-8")
        result = self.orch("board", "list")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dentro del repo", result.stderr)

    def test_config_without_state_means_classic(self) -> None:
        (self.repo / ".agent-team.json").write_text("{}", encoding="utf-8")
        self.assertNotEqual(self.orch("board", "list").returncode, 0)  # el estado sigue en knowledge/


class KnowledgePrefixedRefs(KnowledgeLayout):
    PREFIXED = True


if __name__ == "__main__":
    unittest.main(verbosity=2)
