"""给 herdr 报登记的主会话的续命令（herdr 重启后按起主会话的参数拉回）：main-session.json 记的 pane 里 herdr 认出的 Codex
主会话，后台维护（drover upkeep）把"codex resume <herdr 报的会话> <起主会话的参数>"报给 herdr——不管它是 drover start 起的还是
手动起、后来登记上的；会话变了（/new）重报，没变不重报；herdr 还没有会话 ID、没登记主会话、登记的 pane 里不是 Codex 的不报；
Claude Code 主会话不报（起主会话的参数是空的，herdr 自己拼的就一样）。编排者、worker 的同步照旧。

herdr 是假的（selftest_fakes）：按真 herdr 0.9.5 校验续命令、按会话和 seq 收下或静默丢。命令在进程里跑 main()，假时钟。
"""

from __future__ import annotations

import fcntl
import json
import unittest

from selftest_support import DroverTestCase, patch_clock, run_cli

MAIN_PANE = "w1:p1"
# drover start 起 Codex 主会话的参数（-s danger-full-access 和 codex 的公共参数），续命令接在 codex resume <id> 后面。
MAIN_ARGS = ["-s", "danger-full-access", "--no-daemon", "--no-alt-screen", "-c", "check_for_update_on_startup=false"]


class MainResumeTests(DroverTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.assert_fake_herdr()
        self.d = self.load_drover()
        self.clock = patch_clock(self.d)
        self.main_file = self.state / "main-session.json"

    def register(self, pane: str = MAIN_PANE) -> bytes:
        """main-register 登记过 Codex 主会话的样子（session_id、source 是 null），返回写下的字节。"""
        self.main_file.write_text(json.dumps({"session_id": None, "pane_id": pane, "source": None, "at": 1.0}))
        return self.main_file.read_bytes()

    @staticmethod
    def agent(session: str = "cx-1", kind: str = "codex", pane: str = MAIN_PANE) -> dict:
        return {"status": "idle", "agent": kind, "pane_id": pane, "session": session}

    def upkeep(self) -> dict:
        code, out, err = run_cli(self.d, "upkeep")
        self.assertEqual(code, 0, err)
        return json.loads(out)["resume_sync"]

    def reports(self) -> list:
        """假 herdr 收到的每一次 pane report-agent-session（收没收都记）。"""
        return self.herdr_state().get("resume_reports", [])

    def stored(self, name: str = "drover"):
        """herdr 现在为这个 agent 存着的续命令（假 herdr 收下的）。"""
        return (self.herdr_state()["agents"].get(name) or {}).get("resume_argv")

    def hold_lock(self, name: str):
        path = self.state / "locks" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, "a+")
        fcntl.flock(fh, fcntl.LOCK_EX)
        self.addCleanup(fh.close)
        return fh

    def test_registered_codex_main_reported(self) -> None:
        """登记的 Codex 主会话、herdr 有会话 ID：报 codex resume <id> -s danger-full-access --no-daemon …（source / agent 是
        herdr:codex / codex，herdr 收下）；会话没变再跑不重报；main-session.json 一个字节都不变"""
        original = self.register()
        self.set_agents(drover=self.agent())
        want = ["codex", "resume", "cx-1", *MAIN_ARGS]
        sync = self.upkeep()
        self.assertEqual(sync, {"reported": [{"name": "drover", "session_id": "cx-1", "argv": want}], "failed": [],
                                "busy": []})
        [report] = self.reports()
        self.assertEqual({k: report[k] for k in ("pane", "source", "agent", "session", "argv", "applied")},
                         {"pane": MAIN_PANE, "source": "herdr:codex", "agent": "codex", "session": "cx-1", "argv": want,
                          "applied": True})
        self.assertEqual(self.stored(), want)
        self.assertEqual(self.upkeep()["reported"], [])
        self.assertEqual(len(self.reports()), 1)
        self.assertEqual(self.main_file.read_bytes(), original)

    def test_hand_started_main_reported_with_main_args(self) -> None:
        """手动起、登记上的主会话（herdr 里还没改名，或者叫别的什么都不管：认的是登记的 pane）同样按起主会话的参数报"""
        self.register()
        state = self.herdr_state()
        state["panes"] = {MAIN_PANE: {"agent": "codex", "session": "cx-9", "status": "working"}}
        self.set_herdr_state(state)
        want = ["codex", "resume", "cx-9", *MAIN_ARGS]
        self.assertEqual(self.upkeep()["reported"], [{"name": "drover", "session_id": "cx-9", "argv": want}])
        self.assertEqual(self.herdr_state()["panes"][MAIN_PANE]["resume_argv"], want)

    def test_new_session_reported_again(self) -> None:
        """Codex /new 以后 herdr 换了会话、清掉了名字：重报新会话的续命令；之后没变不再报"""
        self.register()
        self.set_agents(drover=self.agent())
        self.upkeep()
        state = self.herdr_state()
        state["agents"] = {}
        state["panes"] = {MAIN_PANE: {"agent": "codex", "session": "cx-2", "status": "idle"}}
        self.set_herdr_state(state)
        self.clock.sleep(1)
        want = ["codex", "resume", "cx-2", *MAIN_ARGS]
        self.assertEqual(self.upkeep()["reported"], [{"name": "drover", "session_id": "cx-2", "argv": want}])
        self.assertEqual((self.reports()[-1]["argv"], self.reports()[-1]["applied"]), (want, True))
        self.assertEqual(self.herdr_state()["panes"][MAIN_PANE]["resume_argv"], want)
        self.assertEqual(self.upkeep()["reported"], [])
        self.assertEqual(len(self.reports()), 2)

    def test_not_reported(self) -> None:
        """不报（也不算失败）：herdr 还没有会话 ID（codex 还没发出第一句话）、没登记过主会话、登记的 pane 里是 Claude Code
        （起主会话的参数是空的，herdr 自己拼的 claude --resume <id> 就一样；也不为它读屏）、登记的 pane 里没有 agent（叫 drover
        的 agent 在别的 pane 里也不算）"""
        cases = {
            "herdr 还没有会话 ID": (MAIN_PANE, self.agent(session="")),
            "没登记主会话": (None, self.agent()),
            "登记的 pane 里是 Claude Code": (MAIN_PANE, self.agent(session="cl-1", kind="claude")),
            "登记的 pane 里没有 agent": ("w1:p9", self.agent()),
        }
        for label, (pane, main) in cases.items():
            with self.subTest(label):
                self.main_file.unlink(missing_ok=True)
                if pane:
                    self.register(pane)
                self.set_herdr_state({"agents": {"drover": main}})
                self.assertEqual(self.upkeep(), {"reported": [], "failed": [], "busy": []})
                self.assertEqual(self.reports(), [])
                self.assertEqual([c for c in self.herdr_calls() if c[:2] == ["agent", "read"]], [])

    def test_failure_retried_next_round(self) -> None:
        """报失败（herdr 报错）进 failed 写原因，下一轮再报；正在被别的后台维护处理（锁被拿着）的这一轮跳过（busy）"""
        self.register()
        self.set_agents(drover=self.agent())
        state = self.herdr_state()
        state["fail"] = {"pane report-agent-session": {"code": "server_unavailable", "message": "boom"}}
        self.set_herdr_state(state)
        sync = self.upkeep()
        self.assertEqual([r["name"] for r in sync["failed"]], ["drover"])
        self.assertIn("server_unavailable", sync["failed"][0]["reason"])
        state = self.herdr_state()
        state["fail"] = {}
        self.set_herdr_state(state)
        lock = self.hold_lock("agent-drover.lock")
        self.assertEqual(self.upkeep(), {"reported": [], "failed": [], "busy": ["drover"]})
        lock.close()
        self.assertEqual([r["session_id"] for r in self.upkeep()["reported"]], ["cx-1"])
        self.assertEqual(self.stored(), ["codex", "resume", "cx-1", *MAIN_ARGS])

    def test_orchestrators_and_workers_alongside(self) -> None:
        """同一轮里编排者（orch.json）、worker（worker 记录）照旧按各自的参数报、记进各自的文件，主会话也报"""
        self.register()
        (self.state / "t2").mkdir()
        orch = {"slug": "t2", "name": "orch-t2", "kind": "codex", "pane_id": "w9:p3", "default_kind": "claude",
                "parent": None, "model": None, "effort": None, "started": "12-11 10:00"}
        (self.state / "t2" / "orch.json").write_text(json.dumps(orch))
        (self.state / "s1").mkdir()
        worker = {"name": "w1", "slug": "s1", "kind": "claude", "model": "sonnet", "effort": "low", "add_dirs": [],
                  "pane_id": "w1:p2", "started_at": 1.0, "state": "running"}
        (self.state / "s1" / "w1.agent.json").write_text(json.dumps(worker))
        self.set_agents(drover=self.agent(), **{"orch-t2": self.agent("o-2", pane="w9:p3"),
                                                "w1": self.agent("w-1", kind="claude", pane="w1:p2")})
        sync = self.upkeep()
        argv = {r["name"]: r["argv"] for r in sync["reported"]}
        self.assertEqual(sorted(argv), ["drover", "orch-t2", "w1"])
        self.assertEqual(argv["drover"], ["codex", "resume", "cx-1", *MAIN_ARGS])
        self.assertEqual(argv["orch-t2"][:5], ["codex", "resume", "o-2", "-s", "danger-full-access"])
        self.assertEqual((argv["w1"][:3], argv["w1"][-2:]), (["claude", "--model", "sonnet"], ["--resume", "w-1"]))
        self.assertEqual(json.loads((self.state / "t2" / "orch.json").read_text())["resume_reported_session"], "o-2")
        self.assertEqual(json.loads((self.state / "s1" / "w1.agent.json").read_text())["resume_reported_session"], "w-1")
        self.assertEqual(self.upkeep()["reported"], [])


if __name__ == "__main__":
    unittest.main()
