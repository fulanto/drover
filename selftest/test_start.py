#!/usr/bin/env python3
"""drover start：从普通终端敲一条命令开主会话 / 回到主会话。

假 herdr（selftest_fakes）：state["server"] = "stopped" 是后台 server 没开，裸 herdr（不带参数）会把它开起来并记进
state["attaches"]；server 开着时裸 herdr 打印一行 FAKE-HERDR-UI 就退出（真的 herdr 是接进界面）。
drover start 结尾是把自己换成 herdr（接进界面），又要求输入输出是终端，所以这里都起真的子进程：普通终端的用例接一个假终端
（pty），"已经在 Herdr 里"的用例不接（那条路不需要终端）。起 agent 后等的那几秒是真等。
"""

from __future__ import annotations

import fcntl
import json
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import time
import unittest
from pathlib import Path
from typing import Callable, Optional

from selftest_support import DROVER, DroverTestCase

UI = "FAKE-HERDR-UI"
ENTER_HINT = "按回车"
# 两个宿主都装了时问的那句（一次启动只出现一次）、等输入的那一行的结尾（每问一次出现一次）
ASK = "主会话起哪个"
PROMPT = "后回车："
INSIDE_HERDR = {"HERDR_ENV": "1", "HERDR_PANE_ID": "w9:p9"}
ROWS, COLS = 40, 120
CODEX_MAIN_ARGS = ["-s", "danger-full-access", "--no-daemon", "--no-alt-screen", "-c", "check_for_update_on_startup=false"]
LOGIN_SCREEN = "Welcome to Claude Code\n\nSelect login method:\n❯ 1. Claude account with subscription\n  2. Anthropic Console account"


def default_sigint() -> None:
    """子进程里把 SIGINT 放回默认：跑自测的那一层可能把它忽略了（后台跑的），那样 Python 不会把它变成 KeyboardInterrupt。"""
    signal.signal(signal.SIGINT, signal.SIG_DFL)


class StartCase(DroverTestCase):
    """准备和执行 drover start 的公共部分（不带用例：test_herdr_bin.py 的"用自带的 herdr 起"也用它）。"""

    def setUp(self) -> None:
        super().setUp()
        self.assert_fake_herdr()
        self.env.pop("XDG_CONFIG_HOME", None)  # herdr 的配置文件默认按 HOME 算；要换位置的用例自己加
        self.herdr_config = self.home / ".config" / "herdr" / "config.toml"
        self.install_record(["claude"])  # 只装了一个：不问起哪个。两个都装了的用例自己写（both_installed）
        self.calls_when_asked: list = []

    # ---- 准备

    def install_record(self, hosts: Optional[list]) -> None:
        path = self.state / "drover-install.json"
        if hosts is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(json.dumps({"hosts": hosts, "mode": "copy"}))

    def herdr(self, **extra) -> None:
        """假 herdr 的状态：默认 server 开着、里面什么都没有。"""
        self.set_herdr_state({"agents": {}, "worktrees": [], **extra})

    def main_shell(self) -> dict:
        """主工作台目录里有一个空着的 shell pane（裸 herdr 在主工作台里起 server 时自己建的那个）。"""
        return {"workspaces": [{"workspace_id": "w1", "label": self.work.name, "focused": True}], "shells": ["w1:p1"],
                "pane_info": {"w1:p1": {"cwd": str(self.work), "workspace_id": "w1"}}}

    def main_agent(self, **over) -> dict:
        return {"status": "idle", "cwd": str(self.work), "agent": "claude", "pane_id": "w1:p1", "workspace_id": "w1", **over}

    def both_installed(self, **starting) -> None:
        """安装记录里 claude、codex 都有；herdr 里还没有主会话，主工作台有一个空着的 shell pane。starting 是起来的那个
        agent 的样子（选 codex 的用例写 agent="codex"）。"""
        self.install_record(["claude", "codex"])
        self.herdr(starting={"drover": {"status": "idle", **starting}}, **self.main_shell())

    # ---- 执行

    def start(self, *args: str, env: Optional[dict] = None, timeout: float = 90, answers: tuple = (),
              stdin: Optional[int] = None, when_asked: Optional[Callable] = None,
              script: Optional[Path] = None) -> tuple:
        """在假终端里敲 drover start。屏幕上出现"按回车"就按一次回车；每出现一次"起哪个"的输入提示，照 answers 的顺序答
        一个（字节是敲进终端的，整数是发给进程的信号），答之前 herdr 被调过的命令记进 self.calls_when_asked、再调一次
        when_asked（提问摆着的时候别处发生的事）。stdin 给了就是输入不接终端（输出照接）。script 给了就执行它（另一份
        bin/drover，比如假发布包里的）。返回 (退出码, 终端上的全部输出)。"""
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
        proc = subprocess.Popen([sys.executable, str(script or DROVER), "start", *args], env={**self.env, **(env or {})},
                                cwd=str(self.tmp), stdin=slave if stdin is None else stdin, stdout=slave, stderr=slave,
                                start_new_session=True, preexec_fn=default_sigint)
        os.close(slave)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        out, answered, deadline = bytearray(), False, time.monotonic() + timeout
        left, self.calls_when_asked = list(answers), []
        try:
            while time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], 0.2)
                if ready:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError:  # Linux：对面都关了
                        break
                    if not chunk:
                        break
                    out += chunk
                    if not answered and ENTER_HINT.encode() in out:
                        answered = True
                        os.write(master, b"\n")
                    if left and out.count(PROMPT.encode()) > len(self.calls_when_asked):
                        self.calls_when_asked.append(self.herdr_calls())
                        if when_asked:
                            when_asked()
                        self.reply(proc, master, left.pop(0))
                elif proc.poll() is not None:
                    break
        finally:
            os.close(master)
        try:
            code = proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            self.fail(f"drover start 没在 {timeout} 秒内结束：\n{out.decode('utf-8', 'replace')}")
        return code, out.decode("utf-8", "replace").replace("\r\n", "\n")

    @staticmethod
    def reply(proc: subprocess.Popen, master: int, answer) -> None:
        if isinstance(answer, int):
            proc.send_signal(answer)
        else:
            os.write(master, answer)

    def calls(self, *head: str) -> list:
        return [c for c in self.herdr_calls() if c[:len(head)] == list(head)]

    def assert_asked_before_launching(self, times: int) -> None:
        """问了 times 次，每次问的时候都还没往 pane 里敲启动命令、没建 workspace。"""
        self.assertEqual(len(self.calls_when_asked), times)
        for calls in self.calls_when_asked:
            self.assertEqual([c for c in calls if c[:2] in (["agent", "start"], ["workspace", "create"])], [], calls)

    def main_session_lookups(self) -> int:
        """动手起主会话（第一步是看主工作台有没有现成的 pane）之前，找了几次主会话：每找一次查一次 herdr 里有哪些 agent。"""
        calls = self.herdr_calls()
        launch = next(i for i, c in enumerate(calls) if c[:2] == ["pane", "list"])
        return len([c for c in calls[:launch] if c[:2] == ["agent", "list"]])

    def update_herdr(self, **changes) -> None:
        """drover start 跑到一半时改假 herdr 的状态（别的终端里发生的事）。"""
        state = self.herdr_state()
        state.update(changes)
        self.set_herdr_state(state)

    def assert_nothing_started(self) -> None:
        self.assertEqual(self.calls("agent", "start"), [])
        self.assertEqual(self.calls("workspace", "create"), [])
        self.assertEqual(self.calls("agent", "focus"), [])
        self.assertNotIn([], self.herdr_calls())  # 也没接进界面

    def assert_attached_once(self, out: str) -> None:
        """最后接进了界面：裸 herdr 在终端里跑了，而且 server 开着时只跑这一次。"""
        self.assertIn(UI, out)
        attaches = [a for a in self.herdr_state()["attaches"] if not a["started_server"]]
        self.assertEqual([(a["tty"], a["size"]) for a in attaches], [(True, [COLS, ROWS])], attaches)
        self.assertEqual(self.herdr_calls()[-1], [], "接进界面必须是最后一步")

    def started(self) -> list:
        """起 agent 的那条 herdr 命令（去掉 --timeout 的值）。"""
        found = self.calls("agent", "start")
        self.assertEqual(len(found), 1, self.herdr_calls())
        cmd = found[0]
        at = cmd.index("--timeout")
        self.assertLessEqual(int(cmd[at + 1]), 120000, "herdr 等主会话起来的上限不超过两分钟")
        return cmd[:at] + cmd[at + 2:]

    def timed_out_launch(self, running: Optional[str], **start_kw) -> str:
        """第一次敲：herdr 等到上限报超时。running 是那时 w1:p1 前台还在跑的程序（启动命令还没出结果），None 是已经回到
        shell（命令跑完了）。start_kw 给 start()。返回终端上的输出。"""
        left = {"pgid": 77, "procs": [{"pid": 77, "argv0": running, "name": running}]} if running else None
        self.herdr(starting={"drover": {"times_out": left}}, **self.main_shell())
        code, out = self.start(**start_kw)
        self.assertEqual(code, 0, out)
        return out

    def launch_panes(self) -> list:
        """到现在为止每次 herdr agent start 敲进去的 pane。"""
        return [c[c.index("--pane") + 1] for c in self.calls("agent", "start")]


class StartTests(StartCase):
    # ---- server 没开

    def test_server_stopped_starts_server_then_main_session(self) -> None:
        self.herdr(server="stopped", on_server_start=self.main_shell(), starting={"drover": {"status": "idle"}})
        code, out = self.start()
        self.assertEqual(code, 0, out)
        first = self.herdr_state()["attaches"][0]
        # server 是裸 herdr 自己起的（和用户手敲 herdr 一样），在主工作台目录里、带着真实终端的尺寸
        self.assertEqual((first["started_server"], first["tty"], first["size"], os.path.realpath(first["cwd"])),
                         (True, True, [COLS, ROWS], os.path.realpath(self.work)))
        self.assertEqual(self.calls("server"), [])
        # 只装了 claude：不问，起它；起在裸 herdr 建好的那个 pane 上，不另建 workspace
        self.assertNotIn(ASK, out)
        self.assertEqual(self.started(), ["agent", "start", "drover", "--kind", "claude", "--pane", "w1:p1", "--"])
        self.assertEqual(self.calls("workspace", "create"), [])
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "drover"]])
        self.assert_attached_once(out)
        self.assertIn("focus=drover", out)
        self.assertNotIn(ENTER_HINT, out)
        # 没有 herdr 配置文件：建一个只关首次启动那两个框的
        self.assertEqual(self.herdr_config.read_text(), "onboarding = false\n")

    def test_server_fails_to_start(self) -> None:
        self.herdr(server="stopped", server_start_fail=True)
        code, out = self.start()
        self.assertEqual(code, 1, out)
        self.assertIn("server 没起来", out)
        self.assertEqual(self.calls("agent", "start"), [])
        self.assertNotIn(UI, out)

    def test_restored_unnamed_main_session_is_not_doubled(self) -> None:
        """重启电脑后：herdr 恢复出原来的主会话（手敲起来、由 hook 改名的那种，名字不恢复），orch 里还有一个同目录的编排者。"""
        restored = {"workspaces": [{"workspace_id": "w1", "label": self.work.name}, {"workspace_id": "w2", "label": "orch"}],
                    "panes": {"w2:p1": {"agent": "claude", "status": "unknown", "cwd": str(self.work), "workspace_id": "w2"},
                              "w1:p1": {"agent": "claude", "status": "unknown", "cwd": str(self.work), "workspace_id": "w1",
                                        "session": "s-1"}}}
        self.herdr(server="stopped", on_server_start=restored)
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.calls("agent", "start"), [])
        self.assertEqual(self.calls("workspace", "create"), [])
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "w1:p1"]])
        self.assert_attached_once(out)

    # ---- server 开着

    def test_existing_main_session_only_attaches(self) -> None:
        self.herdr(agents={"drover": self.main_agent()}, **self.main_shell())
        self.herdr_config.parent.mkdir(parents=True)
        mine = "# 我自己的配置\n[keys]\nprefix = \"ctrl+a\"\n"
        self.herdr_config.write_text(mine)
        self.install_record(None)  # 不起新的就用不着知道装的是哪个
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.calls("agent", "start"), [])
        self.assertEqual(self.calls("workspace", "create"), [])
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "drover"]])
        self.assertEqual(self.herdr_state()["attaches"], [{"cwd": os.path.realpath(self.tmp), "tty": True,
                                                           "size": [COLS, ROWS], "started_server": False}])
        self.assert_attached_once(out)
        self.assertEqual(self.herdr_config.read_text(), mine)  # 已有的配置文件一个字都不动

    def test_no_main_no_pane_creates_workspace_codex(self) -> None:
        # 真的 herdr 报的 agent 都带 workspace_id（看板 tab 开在主会话的 workspace 里）
        self.herdr(starting={"drover": {"status": "idle", "agent": "codex", "workspace_id": "w100"}})
        xdg = self.tmp / "xdg"
        code, out = self.start("--kind", "codex", env={"XDG_CONFIG_HOME": str(xdg)})
        self.assertEqual(code, 0, out)
        self.assertEqual(self.herdr_state()["workspace_creates"], [["--cwd", str(self.work), "--focus"]])
        self.assertEqual(self.started(), ["agent", "start", "drover", "--kind", "codex", "--pane", "w100:p1", "--",
                                          *CODEX_MAIN_ARGS])
        self.assert_attached_once(out)
        self.assertEqual((xdg / "herdr" / "config.toml").read_text(), "onboarding = false\n")
        self.assertFalse(self.herdr_config.exists())
        # codex 没有 SessionStart hook：看板 tab 由 drover start 在后台开
        record = self.state / "board-tab.json"
        deadline = time.monotonic() + 20
        while not record.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertTrue(record.exists(), (self.state / "board-tab.log").read_text() if (self.state / "board-tab.log").exists() else "")

    def test_busy_pane_in_main_dir_is_left_alone(self) -> None:
        """主工作台目录里那个 pane 正跑着别的（前台不是 shell）：不往里敲，另建 workspace。"""
        busy = {"w1:p1": {"pgid": 77, "procs": [{"pid": 77, "argv0": "vim", "name": "vim"}]}}
        self.herdr(starting={"drover": {"status": "idle"}}, pane_procs=busy, **self.main_shell())
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.started()[5:7], ["--pane", "w101:p1"])
        self.assert_attached_once(out)

    def test_default_kind_follows_install_record(self) -> None:
        self.install_record(["codex"])
        self.herdr(starting={"drover": {"status": "idle", "agent": "codex"}}, **self.main_shell())
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertNotIn(ASK, out)  # 只装了一个：不问
        self.assertEqual(self.started()[3:5], ["--kind", "codex"])
        self.assertEqual(self.main_session_lookups(), 1)  # 没等过人：主会话只找一次

    # ---- 两个都装了：起哪个由敲命令的人定

    def test_both_installed_asks_and_first_choice_starts_claude(self) -> None:
        self.both_installed()
        code, out = self.start(answers=[b"1\n"])
        self.assertEqual(code, 0, out)
        self.assertEqual((out.count(ASK), out.count(PROMPT)), (1, 1), out)
        self.assertLess(out.index(ASK), out.index("1. Claude Code"))
        self.assertLess(out.index("1. Claude Code"), out.index("2. Codex"))
        self.assert_asked_before_launching(1)
        self.assertEqual(self.started(), ["agent", "start", "drover", "--kind", "claude", "--pane", "w1:p1", "--"])
        self.assertEqual(self.calls("workspace", "create"), [])
        self.assert_attached_once(out)

    def test_both_installed_second_choice_starts_codex(self) -> None:
        self.both_installed(agent="codex")
        code, out = self.start(answers=[b"2\n"])
        self.assertEqual(code, 0, out)
        self.assert_asked_before_launching(1)
        self.assertEqual(self.started(), ["agent", "start", "drover", "--kind", "codex", "--pane", "w1:p1", "--",
                                          *CODEX_MAIN_ARGS])
        self.assertIn(UI, out)

    def test_enter_and_unknown_answers_ask_again(self) -> None:
        """没有默认项：直接回车、不在选项里的数字、别的字都不算选了，各重新问一次。最后选的是第二项，起的也是它。"""
        self.both_installed(agent="codex")
        code, out = self.start(answers=[b"\n", b"3\n", b"codex please\n", b"2\n"])
        self.assertEqual(code, 0, out)
        self.assertEqual((out.count(ASK), out.count(PROMPT)), (1, 4), out)
        self.assert_asked_before_launching(4)
        self.assertEqual(self.started()[3:5], ["--kind", "codex"])

    def test_end_of_input_starts_nothing(self) -> None:
        self.both_installed()
        code, out = self.start(answers=[b"\x04"])  # 行首的 Ctrl-D：终端给出输入结束
        self.assertEqual(code, 1, out)
        self.assertIn("没选", out)
        self.assertIn("主会话没起", out)
        self.assert_nothing_started()

    def test_ctrl_c_at_the_question_starts_nothing(self) -> None:
        self.both_installed()
        code, out = self.start(answers=[signal.SIGINT])
        self.assertEqual(code, 1, out)
        self.assertIn("没选", out)
        self.assertIn("主会话没起", out)
        self.assert_nothing_started()

    def test_agent_running_it_in_a_pane_is_refused_not_chosen_for(self) -> None:
        """agent 在 Herdr 的 pane 里用工具跑（输入输出都不是终端）：问不了，不替用户选，什么都不起。"""
        self.both_installed()
        out = self.drover_json("start", rc=1, input="", env=INSIDE_HERDR)
        self.assertIn("都装了", out["error"])
        self.assertIn("--kind claude", out["error"])
        self.assertIn("--kind codex", out["error"])
        self.assert_nothing_started()

    def test_input_not_a_terminal_is_refused(self) -> None:
        """输出是终端、输入不是（重定向进来的）：一样问不了。"""
        self.both_installed()
        code, out = self.start(env=INSIDE_HERDR, stdin=subprocess.DEVNULL)
        self.assertEqual(code, 1, out)
        self.assertNotIn(PROMPT, out)  # 没有摆出等输入的那一行
        self.assertIn("--kind claude", out)
        self.assertIn("--kind codex", out)
        self.assert_nothing_started()

    def test_typed_in_a_herdr_pane_is_asked_too(self) -> None:
        """用户自己在 Herdr 的 pane 里敲（输入输出是终端）：照样问，选了才起；不接界面。"""
        self.both_installed()
        code, out = self.start(env=INSIDE_HERDR, answers=[b"1\n"])
        self.assertEqual(code, 0, out)
        self.assert_asked_before_launching(1)
        self.assertEqual(self.started()[3:5], ["--kind", "claude"])
        self.assertIn("现在就在 Herdr 里", out)
        self.assertNotIn([], self.herdr_calls())

    def test_main_session_that_appeared_while_asking_is_not_doubled(self) -> None:
        """提问摆着的时候，别的终端把主会话起好了：答完接回那一个（说一句这次没再起），不起第二个——哪怕选的是另一种。"""
        self.both_installed(agent="codex")
        code, out = self.start(answers=[b"2\n"],
                               when_asked=lambda: self.update_herdr(agents={"drover": self.main_agent()}, shells=[]))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.calls("agent", "start"), [])
        self.assertEqual(self.calls("workspace", "create"), [])
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "drover"]])
        self.assertIn("没有再起", out)
        self.assertLess(out.index("没有再起"), out.index(UI))
        self.assert_attached_once(out)

    def test_launch_typed_elsewhere_while_asking_is_not_doubled(self) -> None:
        """提问摆着的时候，别的终端敲进去的启动命令还没出结果（herdr 已经不记着了）：答完不再敲、不另起，指给用户看。"""
        self.both_installed()

        def typed_elsewhere() -> None:
            (self.state / "main-launch.json").write_text(json.dumps({"pane_id": "w1:p1", "workspace_id": "w1"}))
            self.update_herdr(pane_procs={"w1:p1": {"pgid": 77, "procs": [{"pid": 77, "argv0": "sh", "name": "sh"}]}})

        code, out = self.start(answers=[b"1\n"], when_asked=typed_elsewhere)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.calls("agent", "start"), [])
        self.assertEqual(self.calls("workspace", "create"), [])
        self.assertIn("还没起来", out)
        self.assertEqual(self.calls("workspace", "focus"), [["workspace", "focus", "w1"]])
        self.assertIn(UI, out)

    def test_kind_flag_is_not_asked(self) -> None:
        self.both_installed(agent="codex")
        code, out = self.start("--kind", "codex")
        self.assertEqual(code, 0, out)
        self.assertNotIn(ASK, out)
        self.assertEqual(self.started()[3:5], ["--kind", "codex"])
        self.assertEqual(self.main_session_lookups(), 1)  # 没等过人：主会话只找一次

    def test_existing_main_session_is_not_asked(self) -> None:
        self.install_record(["claude", "codex"])
        self.herdr(agents={"drover": self.main_agent()}, **self.main_shell())
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertNotIn(ASK, out)
        self.assertEqual(self.calls("agent", "start"), [])
        self.assert_attached_once(out)

    def test_unfinished_launch_is_not_asked_again(self) -> None:
        """选过、启动命令敲进去了还没出结果：再敲一次不再问，也不再起。"""
        self.install_record(["claude", "codex"])
        out = self.timed_out_launch("sh", answers=[b"1\n"])
        self.assertEqual(out.count(PROMPT), 1, out)
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertNotIn(ASK, out)
        self.assertEqual(self.launch_panes(), ["w1:p1"])

    # ---- 不认识的界面、起不来：照样接进去，先说一句

    def test_unknown_screen_says_so_then_attaches(self) -> None:
        self.herdr(starting={"drover": {"status": "blocked", "screen": LOGIN_SCREEN}}, **self.main_shell())
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertIn("要你操作的界面", out)
        self.assertLess(out.index("要你操作的界面"), out.index(UI))
        self.assertIn(ENTER_HINT, out)
        self.assertEqual(self.calls("agent", "send-keys"), [])  # 不认识的界面上不替用户按键
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "drover"]])
        self.assert_attached_once(out)

    def test_claude_without_session_says_not_started_yet(self) -> None:
        """没登录的 Claude Code：herdr 报 idle（实测），但一直没有会话。"""
        self.herdr(starting={"drover": {"status": "idle", "session": "", "screen": LOGIN_SCREEN}}, **self.main_shell())
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertIn("对话还没开始", out)
        self.assertLess(out.index("对话还没开始"), out.index(UI))
        self.assert_attached_once(out)

    def test_agent_start_failure_still_attaches(self) -> None:
        self.herdr(fail={"agent start": {"code": "timeout", "message": "timed out waiting for agent startup"}},
                   pane_output={"w1:p1": "zsh: command not found: laude"}, **self.main_shell())
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertIn("主会话没起来", out)
        self.assertIn("timed out waiting for agent startup", out)
        self.assertIn("~/.drover/bin/drover start", out)
        self.assertEqual(self.calls("workspace", "focus"), [["workspace", "focus", "w1"]])  # 没有 agent 可聚焦：聚焦它的 workspace
        self.assert_attached_once(out)

    # ---- 慢启动：慢不等于没起来；再敲一次不重复起

    def test_slow_start_says_it_is_waiting(self) -> None:
        self.herdr(starting={"drover": {"status": "idle", "takes": 12}}, **self.main_shell())
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertIn("还在等", out)
        self.assertNotIn("没起来", out)
        self.assertNotIn(ENTER_HINT, out)
        self.assert_attached_once(out)

    def test_program_that_comes_up_after_timeout_is_the_main_session(self) -> None:
        """herdr 等到上限报了超时，启动命令还在 pane 里跑；程序随后起来：再敲一次，它就是主会话（叫 drover），只有一个。"""
        out = self.timed_out_launch("sh")
        self.assertIn("还没起来", out)
        self.assertNotIn("主会话没起来", out)  # 那句是命令跑完了、程序没出来时说的
        self.assertLess(out.index("还没起来"), out.index(UI))
        self.assertIn(ENTER_HINT, out)
        self.assertEqual(self.calls("workspace", "focus"), [["workspace", "focus", "w1"]])
        state = self.herdr_state()
        state.update(pane_procs={}, shells=[], panes={"w1:p1": {"agent": "claude", "status": "idle", "cwd": str(self.work),
                                                                 "workspace_id": "w1"}})
        self.set_herdr_state(state)
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertNotIn(ENTER_HINT, out)
        self.assertEqual(self.launch_panes(), ["w1:p1"])  # 还是第一次那一条：没有再敲启动命令
        self.assertEqual(self.calls("workspace", "create"), [])
        state = self.herdr_state()
        self.assertEqual((state["agents"], state["panes"]["w1:p1"].get("name")), ({}, "drover"))

    def test_typing_again_while_program_runs_in_pane_starts_nothing(self) -> None:
        """第二次敲时 pane 里已经有程序在跑（claude 起来了，herdr 还没认出它）：不往里敲启动命令，也不另起一个。"""
        self.timed_out_launch("claude")
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.launch_panes(), ["w1:p1"])
        self.assertEqual(self.calls("workspace", "create"), [])
        self.assertIn("还没起来", out)
        self.assertEqual(self.calls("workspace", "focus")[-1], ["workspace", "focus", "w1"])
        self.assertIn(UI, out)

    def test_typing_again_after_launch_ended_without_program_retries(self) -> None:
        """超时的时候 pane 已经回到 shell（命令不存在、程序一起来就退了）：说没起来；再敲一次，在同一个 pane 里重起。"""
        out = self.timed_out_launch(None)
        self.assertIn("主会话没起来", out)
        state = self.herdr_state()
        state["starting"] = {"drover": {"status": "idle"}}
        self.set_herdr_state(state)
        code, out = self.start()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.launch_panes(), ["w1:p1", "w1:p1"])
        self.assertEqual(self.calls("workspace", "create"), [])
        self.assertNotIn(ENTER_HINT, out)

    # ---- 已经在 Herdr 里：不嵌套

    def test_inside_herdr_does_not_nest(self) -> None:
        self.herdr(agents={"drover": self.main_agent()}, **self.main_shell())
        p = self.drover("start", env=INSIDE_HERDR)
        self.assertIn("现在就在 Herdr 里", p.stdout)
        self.assertIn("w1:p1", p.stdout)
        self.assertIn(self.work.name, p.stdout)
        self.assertNotIn([], self.herdr_calls())
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "drover"]])
        self.assertFalse(self.herdr_config.exists())

    def test_inside_herdr_without_main_session_starts_one(self) -> None:
        self.herdr(starting={"drover": {"status": "idle"}}, **self.main_shell())
        p = self.drover("start", env=INSIDE_HERDR)
        self.assertIn("现在就在 Herdr 里", p.stdout)
        self.assertEqual(self.started()[:7], ["agent", "start", "drover", "--kind", "claude", "--pane", "w1:p1"])
        self.assertNotIn([], self.herdr_calls())
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "drover"]])

    # ---- 用不了的情况

    def test_needs_a_terminal_outside_herdr(self) -> None:
        self.herdr(server="stopped", on_server_start=self.main_shell(), starting={"drover": {"status": "idle"}})
        out = self.drover_json("start", rc=1)
        self.assertIn("终端", out["error"])
        self.assertEqual(self.herdr_calls(), [])
        self.assertFalse(self.herdr_config.exists())

    def test_no_install_record_asks_for_kind(self) -> None:
        self.install_record(None)
        self.herdr(**self.main_shell())
        code, out = self.start()
        self.assertEqual(code, 1, out)
        self.assertIn("--kind", out)
        self.assertEqual(self.calls("agent", "start"), [])

    def test_no_workspace_configured(self) -> None:
        (self.state / "config.json").write_text("{}")
        self.herdr()
        code, out = self.start()
        self.assertEqual(code, 1, out)
        self.assertIn("没有配置主工作台", out)
        self.assertEqual(self.herdr_calls(), [])


if __name__ == "__main__":
    unittest.main()
