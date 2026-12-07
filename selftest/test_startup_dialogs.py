"""启动弹窗：agent-start / orch-start 起的 agent 停在已知弹窗上时自动处理，认不出的不按任何键。

Claude Code 对 --add-dir 加进来、这个会话没用过的目录弹 "Adding a new directory:" 信任框，光标默认在否定项：要先按 down 移到
"Yes, add it" 再回车，直接回车 agent 就不带这个目录起来（2.1.327 是直接退出）。有没有弹窗按屏幕认，不按 herdr 报的状态：
2.1.327 的框 herdr 报 blocked（真实样本 TRUST_ADD_DIR），2.1.337 的框 herdr 认不出、报 idle（真实样本 TRUST_ADD_DIR_337）。
在进程里跑 agent-start / orch-start（build_parser 解析参数、HANDLERS 里的处理函数，和命令行同一条路），herdr 是假的
（selftest_fakes）：state["starting"] 是 agent start 之后的样子，on_keys 按收到的按键整串换屏幕 / 状态。
模块里的 time 换成假时钟（selftest_support.FakeClock）：起步等的 4 秒、按键之间的 0.5 / 1 秒都按假时间，不用真等。
"""

from __future__ import annotations

import unittest

from selftest_screens import (BASH_DIALOG, CODEX_UPDATE, IDLE_337, IDLE_AFTER_START, TRUST_ADD_DIR, TRUST_ADD_DIR_337,
                              TRUST_ADD_DIR_337_NO_CURSOR, TRUST_ADD_DIR_337_YES, TRUST_ADD_DIR_YES, TRUST_FOLDER_LEGACY,
                              TRUST_MOVE_DIR, TRUST_QUOTED_IDLE)
from selftest_support import DroverTestCase, patch_clock

# 2.1.327，herdr 报 blocked。光标在 "No, exit"：down 移到 "Yes, add it"，接着 enter 进入空闲输入框；直接 enter（选了 No, exit）agent 退出。
ADD_DIR_AGENT = {"status": "blocked", "agent": "claude", "screen": TRUST_ADD_DIR,
                 "on_keys": {"down": {"screen": TRUST_ADD_DIR_YES},
                             "down enter": {"status": "idle", "screen": IDLE_AFTER_START},
                             "enter": {"gone": True}}}
# 2.1.337，herdr 报 idle（认不出这个框）。框批掉之前会话没开始（herdr 没有会话 ID，实测）；直接 enter 选的是
# "No, start without it"：不带这个目录起来（实测），这里让它退出，走到就会被用例发现。
ADD_DIR_AGENT_337 = {"status": "idle", "agent": "claude", "session": "", "screen": TRUST_ADD_DIR_337,
                     "on_keys": {"down": {"screen": TRUST_ADD_DIR_337_YES},
                                 "down enter": {"screen": IDLE_337, "session": "s-337"},
                                 "enter": {"gone": True}}}


def asking(screen: str, folder: str) -> str:
    """同一个信任框，问的目录换成 folder。"""
    return screen.replace(" /Users/me/.drover/demo\n", f" {folder}\n")


class StartupDialogTests(DroverTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.assert_fake_herdr()
        self.d = self.load_drover()
        patch_clock(self.d)

    def run_command(self, *argv: str) -> dict:
        args = self.d.build_parser().parse_args(argv)
        return self.d.HANDLERS[args.command](args)

    def starting(self, **agents: dict) -> None:
        state = self.herdr_state()
        state["starting"] = agents
        self.set_herdr_state(state)

    def agent_start(self, name: str) -> dict:
        return self.run_command("agent-start", "--name", name, "--kind", "claude", "--slug", "s1", "--pane", "w1:p1")

    def keys_sent(self, name: str) -> list:
        return [c[3:] for c in self.herdr_calls() if c[:3] == ["agent", "send-keys", name]]

    @staticmethod
    def outcome(out: dict) -> tuple:
        return out["ok"], out["status"], out["startup_dialogs_handled"]

    def test_dialog_table(self) -> None:
        """屏幕底部是哪个启动弹窗（startup_dialog）：两个版本的信任框认成 trust_add_dir（问句在窄 pane 里折行、光标移到了
        Yes、连着弹时还没画出光标都认），旧信任框 trust_folder；Bash 确认框、同一组件的 "Moving to a new directory:"（问句一样、
        标题不同）、codex 的升级框不认；正文里原样出现信任框的文字、底部是正常输入框的不认"""
        def label(screen: str):
            found = self.d.startup_dialog(screen)
            return found and found[1]

        wrapped = TRUST_ADD_DIR.replace("hasn't worked here before", "hasn't worked\n here before")
        self.assertNotEqual(wrapped, TRUST_ADD_DIR)
        self.assertEqual([label(s) for s in (TRUST_ADD_DIR, TRUST_ADD_DIR_YES, wrapped, TRUST_ADD_DIR_337,
                                             TRUST_ADD_DIR_337_YES, TRUST_ADD_DIR_337_NO_CURSOR, TRUST_FOLDER_LEGACY)],
                         ["trust_add_dir"] * 6 + ["trust_folder"])
        self.assertEqual([label(s) for s in (BASH_DIALOG, TRUST_MOVE_DIR, CODEX_UPDATE, IDLE_337, IDLE_AFTER_START,
                                             TRUST_QUOTED_IDLE)], [None] * 6)

    def test_codex_update_check_off(self) -> None:
        """drover 起 codex 带 -c check_for_update_on_startup=false（worker、编排者；复审和续上用同一份参数，见 test_model、
        test_release）：有新版本时 codex 不弹升级框。万一还是弹了（以后的 codex 不认这个键），当成认不出的界面交给编排者，
        不按任何键（升级是全局 npm install -g，由用户决定）"""
        flag = ["-c", "check_for_update_on_startup=false"]
        self.starting(cx={"status": "idle", "agent": "codex", "screen": "› Ask Codex to do anything"})
        self.run_command("agent-start", "--name", "cx", "--kind", "codex", "--slug", "s1", "--pane", "w1:p1")
        args = self.herdr_state()["agents"]["cx"]["args"]
        self.assertIn(flag, [args[i:i + 2] for i in range(len(args) - 1)])
        self.starting(up={"status": "blocked", "agent": "codex", "screen": CODEX_UPDATE})
        out = self.run_command("agent-start", "--name", "up", "--kind", "codex", "--slug", "s1", "--pane", "w1:p2")
        self.assertEqual(self.outcome(out), (False, "blocked", []))
        self.assertIn("不认识的界面", out["error"])
        self.assertEqual(self.keys_sent("up"), [])

    def test_add_dir_trust_agent_start(self) -> None:
        """agent-start：claude 带 --add-dir 起来停在 "Adding a new directory" 信任框（真实样本）→ 先 down 把光标从否定项移到
        "Yes, add it" 再 enter：返回 ok、startup_dialogs_handled 记 trust_add_dir。herdr 报 blocked（2.1.327 的框）和报 idle
        （2.1.337 的框，herdr 认不出）都一样；报 idle 的那个，返回的会话 ID 是批完框以后才有的那个"""
        for name, agent, session in (("w1", ADD_DIR_AGENT, "fake-session-w1"), ("w2", ADD_DIR_AGENT_337, "s-337")):
            with self.subTest(herdr=agent["status"]):
                self.starting(**{name: agent})
                out = self.agent_start(name)
                self.assertEqual(self.outcome(out), (True, "idle", ["trust_add_dir"]))
                self.assertEqual(self.keys_sent(name), [["down"], ["enter"]])
                self.assertEqual(out["session_id"], session)
                args = self.herdr_state()["agents"][name]["args"]
                self.assertEqual(args[args.index("--add-dir") + 1], str(self.state / "s1"))

    def test_add_dir_trust_orch_start(self) -> None:
        """orch-start：编排者停在同一个信任框（herdr 报 blocked 的、报 idle 的）→ 同样 down 再 enter，批完才发开场 prompt
        （在按键之后），开场 prompt 提交了（kickoff_sent 是 started）"""
        command = self.home / ".claude" / "commands" / "drover.md"
        command.parent.mkdir(parents=True)
        command.write_text("# drover\n")
        request = self.tmp / "request.md"
        request.write_text("# 请求\n\n用户原话：测试\n")
        state = self.herdr_state()
        state["workspaces"] = [{"label": "orch", "workspace_id": "w9"}]
        self.set_herdr_state(state)
        for slug, agent in (("t1", ADD_DIR_AGENT), ("t2", ADD_DIR_AGENT_337)):
            with self.subTest(herdr=agent["status"]):
                name = f"orch-{slug}"
                self.starting(**{name: agent})
                out = self.run_command("orch-start", "--slug", slug, "--name", name, "--request-file", str(request),
                                       "--kind", "claude")
                self.assertEqual(self.outcome(out), (True, "idle", ["trust_add_dir"]))
                self.assertEqual(out["kickoff_sent"]["outcome"], "started")
                self.assertEqual(self.keys_sent(name), [["down"], ["enter"]])
                prompts = [text for to, text in self.herdr_state()["prompts"] if to == name]
                self.assertEqual(len(prompts), 1)
                self.assertTrue(prompts[0].startswith(f"你是任务 {slug} 的「编排者」"), prompts[0])
                calls = [c[:3] for c in self.herdr_calls()]
                last_key = max(i for i, c in enumerate(calls) if c == ["agent", "send-keys", name])
                self.assertGreater(calls.index(["agent", "prompt", name]), last_key)

    def test_idle_input_box_no_keys(self) -> None:
        """herdr 报 idle、屏幕底部是正常输入框 → 不按任何键、照常起好：2.1.337 的真实输入框（里面是占位提示）、正文里原样出现了
        信任框的文字（编排者读过 worker 卡住的屏幕）、没装状态 hook 的（一直等不到会话 ID，等满以后再看一眼屏幕）"""
        cases = (("i1", IDLE_337, {}), ("i2", TRUST_QUOTED_IDLE, {}), ("i3", TRUST_QUOTED_IDLE, {"session": ""}))
        for name, screen, extra in cases:
            with self.subTest(name):
                self.starting(**{name: {"status": "idle", "agent": "claude", "screen": screen, **extra}})
                out = self.agent_start(name)
                self.assertEqual(self.outcome(out), (True, "idle", []))
                self.assertEqual(self.keys_sent(name), [])

    def test_consecutive_dialogs_one_by_one(self) -> None:
        """连着弹两个信任框（每个 --add-dir 一个）逐个批完。第二个框刚出现时还没有光标（实测约 0.5 秒，这时按键不生效）：
        等光标出来再按，不放弃、也不抢着按"""
        other = "/Users/me/work/extra"
        second = [asking(s, other) for s in (TRUST_ADD_DIR_337_NO_CURSOR, TRUST_ADD_DIR_337_NO_CURSOR, TRUST_ADD_DIR_337)]
        self.starting(w1={"status": "idle", "agent": "claude", "session": "", "screen": TRUST_ADD_DIR_337, "on_keys": {
            "down": {"screen": TRUST_ADD_DIR_337_YES},
            "down enter": {"screens": second, "reads": 0},  # 之后每读一次屏往后翻一屏：前两次没有光标
            "down enter down": {"screens": [], "screen": asking(TRUST_ADD_DIR_337_YES, other)},
            "down enter down enter": {"screen": IDLE_337, "session": "s-two"}}})
        out = self.agent_start("w1")
        self.assertEqual(self.outcome(out), (True, "idle", ["trust_add_dir", "trust_add_dir"]))
        self.assertEqual(self.keys_sent("w1"), [["down"], ["enter"], ["down"], ["enter"]])
        self.assertEqual(out["session_id"], "s-two")

    def test_dialog_drawn_late(self) -> None:
        """第一眼屏幕上还什么都没画（机器忙时 Claude Code 起得慢，herdr 已经报 idle），信任框是之后才出来的：等不到会话开始
        就再看一眼屏幕，看到框照样批，不把停在框上的 agent 当成起好了"""
        blank = TRUST_ADD_DIR_337.splitlines()[0]  # 只有起它的那行命令
        self.starting(w1={"status": "idle", "agent": "claude", "session": "", "screens": [blank, TRUST_ADD_DIR_337],
                          "on_keys": {"down": {"screens": [], "screen": TRUST_ADD_DIR_337_YES},
                                      "down enter": {"screen": IDLE_337, "session": "s-late"}}})
        out = self.agent_start("w1")
        self.assertEqual(self.outcome(out), (True, "idle", ["trust_add_dir"]))
        self.assertEqual(self.keys_sent("w1"), [["down"], ["enter"]])
        self.assertEqual(out["session_id"], "s-late")

    def test_folder_trust_still_handled(self) -> None:
        """原来的 "Do you trust the files in this folder?"（光标已在 "Yes, proceed"）照样认成 trust_folder：不按 down，直接 enter"""
        self.starting(w1={"status": "blocked", "agent": "claude", "screen": TRUST_FOLDER_LEGACY,
                          "on_keys": {"enter": {"status": "idle", "screen": IDLE_AFTER_START}}})
        out = self.agent_start("w1")
        self.assertEqual(self.outcome(out), (True, "idle", ["trust_folder"]))
        self.assertEqual(self.keys_sent("w1"), [["enter"]])

    def test_unknown_screen_blocked_no_keys(self) -> None:
        """认不出的界面照样返回 blocked、不按任何键：Bash 确认框（真实样本，光标在 "1. Yes"）、
        "Moving to a new directory:"（问句和 --add-dir 的信任框一样，标题不同）"""
        for name, screen in (("u1", BASH_DIALOG), ("u2", TRUST_MOVE_DIR)):
            with self.subTest(name):
                self.starting(**{name: {"status": "blocked", "agent": "claude", "screen": screen}})
                out = self.agent_start(name)
                self.assertEqual(self.outcome(out), (False, "blocked", []))
                self.assertIn("不认识的界面", out["error"])
                self.assertEqual(self.keys_sent(name), [])
                self.assertIn(name, self.herdr_state()["agents"])

    def test_start_failure_carries_pane_output(self) -> None:
        """herdr agent start 失败（超时：pane 的 shell 启动脚本在等按键，把 claude 的第一个字符吃掉了；herdr 的报错是实测的原话）
        → 报错里带 pane 最后的输出（pane_output），一眼看得出是 command not found: laude，不用再去读 pane"""
        state = self.herdr_state()
        state["fail"] = {"agent start": {"code": "timeout", "message": "timed out waiting for agent startup"}}
        state["pane_output"] = {"w1:p1": "[oh-my-zsh] Would you like to update? [Y/n] zsh: command not found: laude\n➜  shop"}
        self.set_herdr_state(state)
        with self.assertRaises(self.d.DroverError) as caught:
            self.agent_start("w1")
        self.assertEqual(caught.exception.message, "herdr agent start 失败")
        self.assertEqual(caught.exception.extra["error"]["code"], "timeout")
        self.assertIn("command not found: laude", caught.exception.extra["pane_output"])
        self.assertEqual(self.keys_sent("w1"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
