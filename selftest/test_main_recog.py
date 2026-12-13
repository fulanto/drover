#!/usr/bin/env python3
"""认主会话时核实 Codex 是不是带 --no-daemon 起的（看板补登记、drover start 接管）。

不带 --no-daemon 的 Codex 界面连着 Codex 的共享后台服务：命令在后台服务里跑、用的是后台服务启动时的环境，drover 认不出它在
哪个窗格（见 test_codex_server.py）。这样的 Codex 不该被改名成 drover、被当成主会话。核实靠 herdr pane process-info 里前台
codex 进程的 argv：
  - 看板 --live：主会话窗格里没名字的 Codex 带 --no-daemon 才补登记；核实是没带的不改名、看板上提示（文本、--plain、--json
    的 main_problem、--live 都有）；核实不了不改名也不提示。已经叫 drover 的没带 --no-daemon 的 Codex 同样提示、不改名；herdr
    里已经有正常的 drover 时不提示。Claude Code 不查。
  - drover start：没名字的、核实是没带的 Codex 跳过它另起，说明跳过了哪个窗格；核实不了的接管、不改名；叫 drover 的核实是
    没带的报错（codex_server），不接管也不另起。
假 herdr 的 pane process-info：state["pane_procs"][P] = {pgid, procs} 时照它返回；没设时已知的 pane 是回到 shell 的样子（前台
没有 codex：核实不了）。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest

from selftest_support import wait_for
from test_board import HEAD_MD, HEAD_PLAIN, BoardTestCase
from test_start import ENTER_HINT, INSIDE_HERDR, UI, StartCase

NATIVE = "/opt/codex/vendor/aarch64-apple-darwin/bin/codex"
NODE_CODEX = "/opt/node/lib/node_modules/@openai/codex/bin/codex.js"
NO_DAEMON = ["-s", "danger-full-access", "--no-daemon", "--no-alt-screen", "-c", "check_for_update_on_startup=false"]
REMOTE = ["--remote", "unix:///tmp/s1.sock", "-s", "danger-full-access"]


def codex_procs(*args: str, node: bool = False) -> dict:
    """pane 前台是一个 codex：原生二进制（npm 包在新 Node 上 execve 成它），node 为真时前面还有旧 Node 上的包装进程，两个参数一样。"""
    procs = [{"pid": 901, "argv0": "codex", "name": "codex", "argv": [NATIVE, *args],
              "cmdline": " ".join([NATIVE, *args])}]
    if node:
        procs.insert(0, {"pid": 900, "argv0": "node", "name": "node", "argv": ["node", NODE_CODEX, *args]})
    return {"pgid": 900 if node else 901, "procs": procs}


class RecogBoardTests(BoardTestCase):
    def setUp(self) -> None:
        super().setUp()
        (self.state / "board-pane.json").write_text(json.dumps({"pane_id": "w1:p101", "main_pane_id": "w1:p1"}))

    def main_pane(self, procs, **agent) -> None:
        """主会话窗格 w1:p1 里的 agent（默认没名字、在主工作台的 codex）和它前台的进程（None：不设，假 herdr 当它回到了 shell）。"""
        state = self.herdr_state()
        state["panes"] = {"w1:p1": {"agent": "codex", "tab_id": "w1:t1", "cwd": str(self.work), **agent}}
        state["pane_procs"] = {"w1:p1": procs} if procs else {}
        self.set_herdr_state(state)

    def live(self) -> str:
        return self.board("--live", "--iterations", "1", "--interval", "0")

    def renames(self) -> list:
        return [c for c in self.herdr_calls() if c[:2] == ["agent", "rename"]]

    def assert_hint(self, text: str, pane: str = "w1:p1") -> None:
        line = next((x for x in text.splitlines() if "--no-daemon" in x), None)
        self.assertIsNotNone(line, text)
        for part in (pane, "共享后台服务", "/quit", "drover start --kind codex"):
            self.assertIn(part, line)

    def assert_live_hint(self, out: str, pane: str = "w1:p1") -> None:
        """--live 那一屏：提示按终端宽度折成几行、没截（恢复步骤在句末），合起来是整句。"""
        lines = out.replace("\033[H\033[2J", "").split("\n")
        start = next((i for i, x in enumerate(lines) if x.startswith("主会话窗格")), None)
        self.assertIsNotNone(start, out)
        hint = "".join(lines[start:start + 4])
        self.assertNotIn("...", hint)  # board_draw 截过的行末尾是"..."
        squashed = re.sub(r"\s+", "", hint)  # 折行处的空格没了
        for part in (pane, "--no-daemon", "共享后台服务", "/quit", "drover start --kind codex"):
            self.assertIn(re.sub(r"\s+", "", part), squashed)

    def assert_no_hint(self, text: str) -> None:
        self.assertNotIn("--no-daemon", text)

    def assert_hint_everywhere(self, pane: str = "w1:p1") -> None:
        """文本、--plain 第一行下面那一行，--json 的 main_problem。"""
        md = self.board().split("\n\n")
        self.assertRegex(md[0], HEAD_MD)
        self.assert_hint(md[1], pane)
        plain = self.board("--plain").splitlines()
        self.assertRegex(plain[0], HEAD_PLAIN)
        self.assert_hint(plain[1], pane)
        problem = json.loads(self.board("--json"))["main_problem"]
        self.assertEqual((problem["reason"], problem["pane_id"]), ("codex_server", pane))
        self.assert_hint(problem["text"], pane)

    def assert_no_hint_anywhere(self) -> None:
        self.assert_no_hint(self.board())
        self.assert_no_hint(self.board("--plain"))
        self.assertIsNone(json.loads(self.board("--json"))["main_problem"])

    def test_unnamed_codex_without_no_daemon_is_not_renamed_and_hinted(self) -> None:
        """手敲的 codex（一个参数都没有，同事现场那种）、--remote 连指定服务的：不改名，看板四种写法都提示"""
        for args in ((), tuple(REMOTE)):
            with self.subTest(args=args):
                self.main_pane(codex_procs(*args))
                out = self.live()
                self.assertNotIn("已补登记", out)
                self.assert_live_hint(out)
                self.assertEqual(self.renames(), [])
                self.assert_hint_everywhere()

    def test_unnamed_codex_with_no_daemon_is_renamed(self) -> None:
        """drover start 起的、herdr 按续命令拉回的、旧 Node 上 npm 包装 + 原生两个进程的：照常补登记，不提示"""
        cases = (codex_procs(*NO_DAEMON), codex_procs("resume", "s-1", *NO_DAEMON), codex_procs(*NO_DAEMON, node=True))
        for procs in cases:
            with self.subTest(procs=procs):
                self.main_pane(procs)
                out = self.live()
                self.assertRegex(out, r"已补登记主会话（\d\d:\d\d，pane w1:p1）")
                self.assert_no_hint(out)
                self.assertEqual(self.renames()[-1], ["agent", "rename", "w1:p1", "drover"])
                self.assert_no_hint_anywhere()

    def test_unverifiable_codex_is_left_alone(self) -> None:
        """核实不了（前台没有 codex：刚退出、还没起来；herdr process-info 出错；herdr 和 ps 都读不到参数）：不改名、不提示"""
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        no_argv = {"pgid": gone.pid, "procs": [{"pid": gone.pid, "argv0": "codex", "name": "codex"}]}
        for procs, fail in ((None, None), (codex_procs(), {"code": "failed", "message": "boom"}), (no_argv, None)):
            with self.subTest(procs=procs, fail=fail):
                self.main_pane(procs)
                state = self.herdr_state()
                state["fail"] = {"pane process-info": fail} if fail else {}
                self.set_herdr_state(state)
                out = self.live()
                self.assertNotIn("已补登记", out)
                self.assert_no_hint(out)
                self.assert_no_hint_anywhere()
        self.assertEqual(self.renames(), [])

    def test_argv_missing_is_read_with_ps(self) -> None:
        """herdr 没给 argv 的进程按 pid 用 ps 补读命令行：带 --no-daemon 的照常补登记"""
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "--no-daemon"])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        self.main_pane({"pgid": proc.pid, "procs": [{"pid": proc.pid, "argv0": "codex", "name": "codex"}]})
        self.assertRegex(self.live(), r"已补登记主会话（\d\d:\d\d，pane w1:p1）")

    def test_claude_is_not_checked(self) -> None:
        self.main_pane(None, agent="claude")
        self.assertRegex(self.live(), r"已补登记主会话（\d\d:\d\d，pane w1:p1）")
        self.assert_no_hint_anywhere()
        self.assertEqual([c for c in self.herdr_calls() if c[:2] == ["pane", "process-info"]], [])

    def test_named_drover_codex_without_no_daemon_is_hinted(self) -> None:
        """旧版看板替它起过名、或者旧版 drover start 接管过的：照样提示，不去改它的名字"""
        self.main_pane(codex_procs(), name="drover")
        out = self.live()
        self.assert_live_hint(out)
        self.assertEqual(self.renames(), [])
        self.assert_hint_everywhere()

    def test_healthy_drover_elsewhere_means_no_hint(self) -> None:
        """herdr 里已经有一个正常的 drover（Claude Code、带 --no-daemon 的 Codex、核实不了的 Codex）：主会话窗格里那个没带
        --no-daemon 的不提示，也不改名"""
        for drover, procs in (({"agent": "claude"}, None), ({"agent": "codex"}, codex_procs(*NO_DAEMON)),
                              ({"agent": "codex"}, None)):
            with self.subTest(drover=drover, procs=procs):
                state = self.herdr_state()
                state["panes"] = {"w1:p1": {"agent": "codex", "tab_id": "w1:t1", "cwd": str(self.work)},
                                  "w2:p1": {"name": "drover", "cwd": str(self.work), **drover}}
                state["pane_procs"] = {"w1:p1": codex_procs(), **({"w2:p1": procs} if procs else {})}
                self.set_herdr_state(state)
                self.assert_no_hint(self.live())
                self.assert_no_hint_anywhere()
        self.assertEqual(self.renames(), [])


class RecogStartTests(StartCase):
    def setUp(self) -> None:
        super().setUp()
        self.install_record(["codex"])

    def codex_in_main(self, procs, **agent) -> None:
        """主工作台的 w1:p1 里有一个 codex（默认没名字），前台进程是 procs（None：没设，假 herdr 当它回到了 shell）。新起的主会话
        在新建的 workspace w100 里。"""
        self.herdr(panes={"w1:p1": {"agent": "codex", "cwd": str(self.work), "workspace_id": "w1", **agent}},
                   pane_procs={"w1:p1": procs} if procs else {},
                   workspaces=[{"workspace_id": "w1", "label": self.work.name}],
                   starting={"drover": {"status": "idle", "agent": "codex", "workspace_id": "w100"}})

    def wait_board_tab(self) -> None:
        """起了 Codex 主会话以后 drover start 在后台开看板 tab：等它跑完，免得用例结束删目录时它还在写。"""
        wait_for(lambda: (self.state / "board-tab.json").exists(), timeout=20)

    def assert_started_elsewhere(self) -> None:
        """另起了一个主会话：新建了一个 workspace，在它的 pane 里起 drover（不是那个 Codex 所在的 w1:p1）。"""
        self.assertEqual(len(self.calls("workspace", "create")), 1)
        self.assertNotEqual(self.started()[6], "w1:p1")

    def test_unnamed_codex_without_no_daemon_is_skipped(self) -> None:
        self.codex_in_main(codex_procs())
        code, out = self.start("--kind", "codex")
        self.assertEqual(code, 0, out)
        self.assert_started_elsewhere()
        self.assertEqual(self.calls("agent", "rename"), [])
        said = out[:out.index(ENTER_HINT)]
        for part in ("没用 pane w1:p1 里的 Codex", "--no-daemon", "共享后台服务", "/quit"):
            self.assertIn(part, said)
        self.assertLess(out.index(ENTER_HINT), out.index(UI))  # 先说跳过了哪个，再接进界面
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "drover"]])
        self.assert_attached_once(out)
        self.wait_board_tab()

    def test_unnamed_codex_without_no_daemon_is_skipped_inside_herdr(self) -> None:
        self.codex_in_main(codex_procs(*REMOTE))
        p = self.drover("start", "--kind", "codex", env=INSIDE_HERDR)
        self.assertIn("现在就在 Herdr 里", p.stdout)
        self.assertIn("没用 pane w1:p1 里的 Codex", p.stdout)
        self.assertIn("--no-daemon", p.stdout)
        self.assert_started_elsewhere()
        self.assertEqual(self.calls("agent", "rename"), [])
        self.wait_board_tab()

    def test_named_drover_codex_without_no_daemon_is_refused(self) -> None:
        """名字被它占着：不接管、也不另起，报错说先在它里面 /quit 再敲 drover start --kind codex"""
        self.codex_in_main(codex_procs(), name="drover")
        code, out = self.start("--kind", "codex")
        self.assertEqual(code, 1, out)
        error = json.loads(out[out.index("{"):])
        self.assertEqual((error["ok"], error["reason"], error["pane_id"]), (False, "codex_server", "w1:p1"))
        for part in ("--no-daemon", "/quit", "drover start --kind codex"):
            self.assertIn(part, error["error"])
        self.assert_nothing_started()
        self.assertEqual(self.calls("agent", "rename"), [])
        inside = self.drover_json("start", "--kind", "codex", rc=1, env=INSIDE_HERDR)
        self.assertEqual((inside["reason"], inside["pane_id"]), ("codex_server", "w1:p1"))
        self.assert_nothing_started()

    def test_unnamed_codex_with_no_daemon_is_adopted_and_named(self) -> None:
        for procs in (codex_procs(*NO_DAEMON), codex_procs("resume", "s-1", *NO_DAEMON)):
            with self.subTest(procs=procs):
                self.codex_in_main(procs)
                p = self.drover("start", env=INSIDE_HERDR)
                self.assertIn("现在就在 Herdr 里", p.stdout)
                self.assertNotIn("--no-daemon", p.stdout)
                self.assertEqual(self.calls("agent", "start"), [])
                self.assertEqual(self.herdr_state()["panes"]["w1:p1"].get("name"), "drover")

    def test_unverifiable_unnamed_codex_is_adopted_without_renaming(self) -> None:
        """前台还没有 codex（herdr 重启后恢复出来、程序还没起来）：接管、不另起，也不改名，等看板之后核实"""
        self.codex_in_main(None)
        p = self.drover("start", env=INSIDE_HERDR)
        self.assertIn("w1:p1", p.stdout)
        self.assertNotIn("--no-daemon", p.stdout)
        self.assertEqual(self.calls("agent", "start"), [])
        self.assertEqual(self.calls("agent", "rename"), [])
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "w1:p1"]])

    def test_unverifiable_named_drover_codex_is_adopted(self) -> None:
        self.codex_in_main(codex_procs())
        state = self.herdr_state()
        state["panes"]["w1:p1"]["name"] = "drover"
        state["fail"] = {"pane process-info": {"code": "failed", "message": "boom"}}
        self.set_herdr_state(state)
        p = self.drover("start", env=INSIDE_HERDR)
        self.assertIn("现在就在 Herdr 里", p.stdout)
        self.assertEqual(self.calls("agent", "start"), [])
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "drover"]])

    def test_claude_is_not_checked(self) -> None:
        self.herdr(panes={"w1:p1": {"agent": "claude", "cwd": str(self.work), "workspace_id": "w1"}},
                   workspaces=[{"workspace_id": "w1", "label": self.work.name}])
        p = self.drover("start", env=INSIDE_HERDR)
        self.assertIn("现在就在 Herdr 里", p.stdout)
        self.assertEqual(self.herdr_state()["panes"]["w1:p1"].get("name"), "drover")
        self.assertEqual(self.calls("pane", "process-info"), [])


if __name__ == "__main__":
    unittest.main()
