"""drover main-register：把主会话在 herdr 里登记成 drover（herdr-oncall 插件按这个名字认主会话）。

- 无名 → 改名为 drover；已经叫 drover → 什么都不做；别的 pane 已经叫 drover → 不动并报出；自己叫别的名字 → 不改；
- 在编排者的 orch workspace 里两种模式都拒绝（编排者的工作目录也是主工作台）；
- --hook（Claude Code 的 SessionStart hook）：工作目录不是主工作台就直接结束（不调 herdr）；先等 herdr 里的
  agent_session 对上 stdin 的 session_id 再判断（/clear 后 herdr 过一会儿才换 session、清名字，探针实测）；
  任何情况退出码都是 0；stdout 只在"工作目录是主工作台、终端是桌面版 Herdr 的"时有一个 JSON，别的情况为空。
- 桌面版 Herdr 的终端（没有 HERDR_ENV=1、有 HC_TERMINAL_ID）：报错说明这是桌面版的终端、运行启动命令（START_CMD）进命令行版；
  HERDR_ENV=1 也在时按命令行版算。
- --hook 登记成功后在后台开看板 tab（和 board --tab 同一个结果，已有就复用）：hook 不等它，开失败不影响登记，没登记上、
  不是主会话的不起。后台那条的输出在 board-tab.log（hook 先写一行"# …"再起它），用例等它跑完再往下。
- 认出主会话后记两样：main-rules.json（载入时的 drover 区块，drover rules 拿它比）、
  登记上了再写 main-session.json（session_id、pane_id、source，rules --hook、watch --main、drover rollup 用）；--hook 和
  Codex 记，Claude Code 第一条消息时的兜底登记只在记录不是这个 pane 时补写（session_id 写 null）；编排者、没登记上的不记。
假 herdr 的 state["panes"] 模拟按 pane 登记的 agent，pending 模拟 herdr 换 session 的延迟（按 agent get 的次数，不按时间）。
等 session 的上限（DROVER_MAIN_REGISTER_WAIT）给得宽：要轮询几次才对上的用例，机器再忙也不会先撞上限；
本来就要等到上限的两个用例（herdr 拿不到 session、一直没有 agent）单独设成 0.3 秒。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import time
import unittest

from selftest_support import DroverTestCase

PANE = "w1:p1"
SHORT_WAIT = "0.3"  # 等到上限的用例：至少再查一次（轮询间隔 0.5 秒）就到上限
LIVE_CMD = "~/.drover/bin/drover board --live"
# 开主会话的命令（bin/drover 的 START_CMD）：提示里给的是完整路径，~/.drover/bin 不在 PATH 上的终端里也能敲。
START_CMD = "~/.drover/bin/drover start"
# 桌面版 Herdr 的终端里每句话都要说到的：这是哪种终端、drover 要在哪用、怎么过去
DESKTOP_PHRASES = ("这是桌面版 Herdr 的终端", "命令行版 Herdr", f"运行 {START_CMD}")
# 以前教人手动做的那几步：有了启动命令之后不该再出现。
MANUAL_STEPS = ("输入 herdr", "cd 到主工作台", "启动 claude 或 codex")


class MainRegisterTests(DroverTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.env.update(HERDR_ENV="1", HERDR_PANE_ID=PANE, HERDR_WORKSPACE_ID="w1", DROVER_MAIN_REGISTER_WAIT="30")
        self.set_panes({PANE: {"session": "s1"}})

    def set_panes(self, panes: dict) -> None:
        state = self.herdr_state()
        state["panes"] = panes
        state["workspaces"] = [{"workspace_id": "w1", "label": "work"}, {"workspace_id": "w9", "label": "orch"}]
        self.set_herdr_state(state)

    def pane(self, pane_id: str = PANE) -> dict:
        return self.herdr_state()["panes"][pane_id]

    def renames(self) -> list:
        return [c for c in self.herdr_calls() if c[:2] == ["agent", "rename"]]

    def hook(self, session: str = "s1", cwd=None, source: str = "startup", input_text=None, quiet: bool = True,
             wait: bool = True):
        """跑 --hook 模式，断言退出码 0、stdout 为空（quiet=False 时不断言 stdout），返回进程结果。登记上了 hook 会在后台起
        board --tab：默认等它跑完再返回（它也读写假 herdr 的状态文件，不等的话会和用例后面的改动撞上）；wait=False 不等。"""
        payload = input_text if input_text is not None else json.dumps(
            {"session_id": session, "cwd": str(cwd or self.work), "hook_event_name": "SessionStart", "source": source})
        p = self.drover("main-register", "--hook", rc=None, cwd=cwd or self.work, input=payload, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        if quiet:
            self.assertEqual(p.stdout, "")
        if wait:
            self.board_runs()
        return p

    def board_runs(self, timeout: float = 30) -> list:
        """hook 在后台起的 board --tab 每一次的输出（board-tab.log：hook 起之前先写一行"# …"，后台那条跑完把 JSON 接在后面）。
        等到每一行"# …"后面都有一份完整的 JSON（都跑完了）才返回；没起过是 []。"""
        log = self.state / "board-tab.log"
        deadline = time.time() + timeout
        while True:
            text = log.read_text() if log.exists() else ""
            try:
                return [json.loads(chunk) for chunk in re.split(r"^# .*\n", text, flags=re.M)[1:]]
            except ValueError:
                if time.time() >= deadline:
                    self.fail(f"后台的 board --tab 过了 {timeout} 秒还没跑完，board-tab.log：\n{text}")
                time.sleep(0.05)

    def tab_creates(self) -> list:
        return [c for c in self.herdr_calls() if c[:2] == ["tab", "create"]]

    def desktop_env(self) -> None:
        """桌面版 Herdr 的终端：没有任何 HERDR_ 变量，有 HC_TERMINAL_ID（herdr-core 给每个终端设的）。"""
        for key in ("HERDR_ENV", "HERDR_PANE_ID", "HERDR_WORKSPACE_ID"):
            self.env.pop(key)
        self.env["HC_TERMINAL_ID"] = "t1"

    def path_without_herdr(self) -> str:
        """去掉所有带 herdr 的目录（不只是假 herdr 的）：绝不能让真 herdr 连上本机 server、改到真实 pane。"""
        path = os.pathsep.join(d for d in self.env["PATH"].split(os.pathsep)
                               if d and not os.path.exists(os.path.join(d, "herdr")))
        self.assertIsNone(shutil.which("herdr", path=path))
        return path

    # ---- 不带 --hook

    def test_unnamed_is_renamed(self) -> None:
        """当前 agent 没有名字：改名为 drover"""
        out = self.drover_json("main-register", cwd=self.work)
        self.assertEqual((out["ok"], out["action"], out["pane_id"], out["name"]), (True, "renamed", PANE, "drover"))
        self.assertEqual(self.renames(), [["agent", "rename", PANE, "drover"]])
        self.assertEqual(self.pane()["name"], "drover")

    def test_already_drover_is_noop(self) -> None:
        """已经叫 drover：什么都不做，不调 rename"""
        self.set_panes({PANE: {"session": "s1", "name": "drover"}})
        out = self.drover_json("main-register")
        self.assertEqual((out["ok"], out["action"]), (True, "already"))
        self.assertEqual(self.renames(), [])

    def test_name_taken_by_other_pane(self) -> None:
        """别的 pane 已经叫 drover（开了第二个主会话）：不动，报出那个 pane"""
        self.set_panes({PANE: {"session": "s1"}, "w2:p1": {"session": "s2", "name": "drover"}})
        out = self.drover_json("main-register", rc=1)
        self.assertFalse(out["ok"])
        self.assertEqual((out["reason"], out["conflict_pane"]), ("conflict", "w2:p1"))
        self.assertIn("w2:p1", out["error"])
        self.assertEqual(self.renames(), [])
        self.assertNotIn("name", self.pane())

    def test_named_agent_not_renamed(self) -> None:
        """自己已经有别的名字（比如 worker）：不改名"""
        self.set_panes({PANE: {"session": "s1", "name": "hca-e2e"}})
        out = self.drover_json("main-register", rc=1)
        self.assertEqual((out["reason"], out["current_name"]), ("named", "hca-e2e"))
        self.assertEqual(self.renames(), [])

    def test_orch_workspace_refused(self) -> None:
        """在编排者的 orch workspace 里：不带 --hook 也拒绝（编排者被 /clear 清掉名字后也像没名字的主会话）"""
        self.env["HERDR_WORKSPACE_ID"] = "w9"
        self.set_panes({PANE: {"session": "s1", "workspace_id": "w9"}})
        out = self.drover_json("main-register", rc=1, cwd=self.work)
        self.assertEqual(out["reason"], "orch_workspace")
        self.hook(cwd=self.work)
        self.assertEqual(self.renames(), [])
        self.assertNotIn("name", self.pane())

    def test_not_in_herdr(self) -> None:
        """普通终端（没有 HERDR_ENV，也没有 HC_TERMINAL_ID）：说不在 Herdr 的 pane 里、用启动命令开主会话"""
        self.env.pop("HERDR_ENV")
        out = self.drover_json("main-register", rc=1)
        self.assertEqual(out["reason"], "not_in_herdr")
        self.assertEqual(out["error"], "不在 Herdr 的 pane 里（HERDR_ENV 不是 1 或没有 HERDR_PANE_ID）：主会话要开在 Herdr 里才能登记，"
                                       f"在终端里运行 {START_CMD} 开")
        self.assertEqual(self.herdr_calls(), [])

    # ---- 桌面版 Herdr 的终端

    def test_desktop_terminal_says_so(self) -> None:
        """桌面版 Herdr 的终端里跑 main-register：报错说明这是桌面版的终端、drover 要在命令行版里用、在这个终端里运行启动命令
        就进去了（reason 仍是 not_in_herdr），不调 herdr；PATH 里没有 herdr 命令时多说一句还没装、指到官方安装页；
        HERDR_ENV=1 也在（在桌面版终端里进了命令行版）按命令行版算，照常登记"""
        self.desktop_env()
        out = self.drover_json("main-register", rc=1, cwd=self.work)
        self.assertEqual(out["reason"], "not_in_herdr")
        for phrase in DESKTOP_PHRASES:
            self.assertIn(phrase, out["error"])
        for phrase in ("不在 Herdr 的 pane 里", "还没有 herdr 命令", *MANUAL_STEPS):
            self.assertNotIn(phrase, out["error"])
        self.assertEqual(self.herdr_calls(), [])

        out = self.drover_json("main-register", rc=1, cwd=self.work, env={"PATH": self.path_without_herdr()})
        for phrase in (*DESKTOP_PHRASES, "还没有 herdr 命令", "https://herdr.dev/tui/docs/install/", "--install-deps"):
            self.assertIn(phrase, out["error"])
        for phrase in MANUAL_STEPS:
            self.assertNotIn(phrase, out["error"])

        self.env.update(HERDR_ENV="1", HERDR_PANE_ID=PANE, HERDR_WORKSPACE_ID="w1")
        self.assertEqual(self.drover_json("main-register", cwd=self.work)["action"], "renamed")

    def test_hook_speaks_in_desktop_terminal(self) -> None:
        """桌面版终端里、工作目录是主工作台：hook 的 stdout 是一个 JSON，systemMessage（Claude Code 显示给用户）和
        hookSpecificOutput.additionalContext（进模型上下文）都说明这是桌面版 Herdr 的终端、要运行启动命令；退出码 0、不调 herdr、
        不登记。别的目录（worker、别处开的会话）、没配主工作台照旧零输出"""
        self.desktop_env()
        out = json.loads(self.hook(quiet=False).stdout)
        self.assertEqual(set(out), {"systemMessage", "hookSpecificOutput"})
        self.assertEqual(set(out["hookSpecificOutput"]), {"hookEventName", "additionalContext"})
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        for text in (out["systemMessage"], out["hookSpecificOutput"]["additionalContext"]):
            for phrase in DESKTOP_PHRASES:
                self.assertIn(phrase, text)
            for phrase in MANUAL_STEPS:
                self.assertNotIn(phrase, text)
        self.assertIn("告诉用户", out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.herdr_calls(), [])
        self.assertFalse((self.state / "main-session.json").exists())
        self.assertFalse((self.state / "board-tab.log").exists())

        other = self.tmp / "elsewhere"
        other.mkdir()
        self.hook(cwd=other)  # 别的目录：stdout 为空（hook() 断言）
        (self.state / "config.json").unlink()
        self.hook()  # 没配主工作台
        self.assertEqual(self.herdr_calls(), [])

    # ---- --hook

    def test_hook_registers_main_session(self) -> None:
        """SessionStart（startup）：工作目录是主工作台、session 对上、没名字 → 改名，stdout 为空"""
        self.hook()
        self.assertEqual(self.pane()["name"], "drover")
        self.assertEqual(self.renames(), [["agent", "rename", PANE, "drover"]])

    def test_hook_waits_for_new_session_after_clear(self) -> None:
        """/clear：hook 刚跑时 herdr 里还是旧 session、旧名字 drover，下一次查才换成新 session 并清掉名字。
        要等 session 对上再判断：否则会把旧名字当成已登记，随后名字被清掉，主会话就丢了名字"""
        self.set_panes({PANE: {"session": "old", "name": "drover", "pending": [{}, {"session": "new", "name": None}]}})
        self.hook(session="new", source="clear")
        self.assertEqual(self.pane()["name"], "drover")
        self.assertEqual(self.pane()["session"], "new")
        self.assertEqual(self.renames(), [["agent", "rename", PANE, "drover"]])
        gets = [c for c in self.herdr_calls() if c[:2] == ["agent", "get"]]
        self.assertGreaterEqual(len(gets), 2)

    def test_hook_waits_until_agent_appears(self) -> None:
        """手动起的会话：hook 刚跑时 herdr 里还没有这个 agent（agent_not_found），等它出现再登记"""
        self.set_panes({PANE: {"session": "s1", "present": False, "pending": [{}, {}, {"present": True}]}})
        self.hook()
        self.assertEqual(self.pane()["name"], "drover")

    def test_hook_without_herdr_session_still_registers(self) -> None:
        """没装 herdr 的状态 hook（herdr 拿不到 agent_session）：等到上限后按现状判断，照样登记"""
        self.env["DROVER_MAIN_REGISTER_WAIT"] = SHORT_WAIT
        self.set_panes({PANE: {}})
        self.hook(session="s9")
        self.assertEqual(self.pane()["name"], "drover")

    def test_hook_skips_outside_workspace(self) -> None:
        """工作目录不是主工作台（worker 的 worktree、别处开的会话）：直接结束，一次 herdr 都不调"""
        other = self.tmp / "elsewhere"
        other.mkdir()
        self.hook(cwd=other)
        self.assertEqual(self.herdr_calls(), [])
        self.assertNotIn("name", self.pane())
        self.assertFalse((self.state / "board-tab.log").exists())  # 也没起后台的 board --tab

    def test_hook_accepts_symlinked_workspace(self) -> None:
        """工作目录按真实路径比：经软链进的主工作台也算"""
        link = self.tmp / "ws-link"
        os.symlink(self.work, link)
        self.hook(cwd=link)
        self.assertEqual(self.pane()["name"], "drover")

    def test_hook_exit_zero_in_every_failure(self) -> None:
        """--hook 任何情况退出码都是 0、stdout 为空：不在 herdr、冲突、herdr 里一直没有这个 agent、herdr 命令找不到、
        stdin 不是 JSON、没有 config.json"""
        self.env["DROVER_MAIN_REGISTER_WAIT"] = SHORT_WAIT  # 一直没有 agent、herdr 命令找不到这两条要等到上限
        self.set_panes({PANE: {"session": "s1"}, "w2:p1": {"name": "drover"}})
        self.hook()  # 冲突
        self.assertEqual(self.renames(), [])

        self.set_panes({PANE: {"session": "s1", "present": False}})
        self.hook()  # 一直没有 agent：等到上限

        self.set_panes({PANE: {"session": "s1"}})
        self.hook(input_text="不是 JSON")  # 没有 session_id、cwd 用进程的工作目录（主工作台）：照样登记
        self.assertEqual(self.pane()["name"], "drover")

        saved_path = self.env["PATH"]
        self.env["PATH"] = self.path_without_herdr()
        self.set_panes({PANE: {"session": "s1"}})
        self.hook()  # 找不到 herdr 命令
        self.env["PATH"] = saved_path

        env_backup = dict(self.env)
        self.env.pop("HERDR_ENV")
        self.hook()  # 不在 herdr
        self.env.clear()
        self.env.update(env_backup)

        (self.state / "config.json").unlink()
        self.hook()  # 没有主工作台
        self.assertNotIn("name", self.pane())

    # ---- --hook 登记成功后在后台开看板 tab

    def test_hook_opens_board_tab(self) -> None:
        """登记成功后 hook 在后台开看板 tab，和 board --tab 同一个结果：tab create（主会话的 workspace、标签"看板"、不抢焦点）、
        在它的 pane 里跑看板、记 board-tab.json；之后的 SessionStart（compact：已经是 drover；/clear：名字被清掉、重新登记）
        复用，不开第二个；hook 的 stdout 照旧为空（hook() 断言）"""
        self.hook()
        runs = self.board_runs()
        self.assertEqual([(r["ok"], r["reused"], r["tab_id"], r["pane_id"]) for r in runs], [(True, False, "w1:t2", "w1:p2")])
        state = self.herdr_state()
        self.assertEqual(state["tabs"], {"w1:t2": {"workspace_id": "w1", "label": "看板", "focus": False}})
        self.assertEqual(state["pane_runs"], [["w1:p2", LIVE_CMD]])
        self.assertEqual(self.record("board-tab.json"),
                         {"tab_id": "w1:t2", "pane_id": "w1:p2", "workspace_id": "w1", "main_pane_id": PANE})

        self.hook(source="compact")
        state = self.herdr_state()
        state["panes"][PANE] = {"session": "s2"}  # /clear：herdr 换了 session、清掉名字（看板 tab 的 pane 留着）
        self.set_herdr_state(state)
        self.hook(session="s2", source="clear")
        self.assertEqual(self.pane()["name"], "drover")
        self.assertEqual([(r["ok"], r["reused"], r["tab_id"]) for r in self.board_runs()],
                         [(True, False, "w1:t2"), (True, True, "w1:t2"), (True, True, "w1:t2")])
        self.assertEqual(len(self.tab_creates()), 1)

    def test_hook_registers_when_board_tab_fails(self) -> None:
        """开看板 tab 失败（herdr tab create 报错）不影响登记：名字改了、main-session.json 写了，hook 退出码 0、stdout 为空；
        失败的原因在 board-tab.log 里"""
        state = self.herdr_state()
        state["fail"] = {"tab create": {"code": "tab_create_failed", "message": "fake herdr: no room"}}
        self.set_herdr_state(state)
        self.hook()
        self.assertEqual(self.pane()["name"], "drover")
        self.assertEqual(self.record("main-session.json")["pane_id"], PANE)
        runs = self.board_runs()
        self.assertEqual((len(runs), runs[0]["ok"]), (1, False))
        self.assertIn("herdr tab create 失败", runs[0]["error"])
        self.assertFalse((self.state / "board-tab.json").exists())

    def test_hook_does_not_wait_for_board_tab(self) -> None:
        """hook 不等看板 tab 开好：另一条 board --tab 正拿着锁（locks/board-tab.lock）时后台那条等着，hook 照样马上返回、
        登记好了、还没有 tab；锁放开后后台那条接着把 tab 开出来"""
        lock = self.state / "locks" / "board-tab.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(lock, "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            started = time.time()
            self.hook(wait=False)
            self.assertLess(time.time() - started, 20)  # 后台那条等锁的上限是 60 秒，hook 没跟着等
            self.assertEqual(self.pane()["name"], "drover")
            time.sleep(1.0)
            self.assertEqual(self.tab_creates(), [])
        runs = self.board_runs()
        self.assertEqual([(r["ok"], r["reused"]) for r in runs], [(True, False)])
        self.assertEqual(len(self.tab_creates()), 1)

    def test_hook_without_registration_opens_nothing(self) -> None:
        """没登记上（别的 pane 已经是 drover）：不起后台的 board --tab"""
        self.set_panes({PANE: {"session": "s1"}, "w2:p1": {"session": "s2", "name": "drover"}})
        self.hook()
        self.assertFalse((self.state / "board-tab.log").exists())
        self.assertEqual(self.tab_creates(), [])

    # ---- 主会话的记录：main-rules.json（载入时的规则）、main-session.json

    BLOCK = "<!-- drover:routing:begin -->\n# drover 路由规则\n- 第一条\n<!-- drover:routing:end -->"

    def write_block(self, block: str = BLOCK) -> None:
        (self.work / "AGENTS.md").write_text("# 个人规则\n\n" + block + "\n")

    def record(self, name: str) -> dict:
        path = self.state / name
        return json.loads(path.read_text()) if path.exists() else {}

    def test_hook_records_rules_and_session(self) -> None:
        """--hook 登记上了：main-rules.json 记下载入时的区块（digest、text），main-session.json 记 session_id、pane_id、
        source、at；/clear 后换成新的；已经叫 drover 也写；stdout 照旧为空（hook() 断言）"""
        self.write_block()
        self.hook(session="s1", source="startup")
        rules = self.record("main-rules.json")
        self.assertEqual((rules["text"], rules["digest"]), (self.BLOCK, hashlib.sha1(self.BLOCK.encode()).hexdigest()))
        session = self.record("main-session.json")
        self.assertEqual({k: session[k] for k in ("session_id", "pane_id", "source")},
                         {"session_id": "s1", "pane_id": PANE, "source": "startup"})
        self.assertIsInstance(session["at"], float)

        self.set_panes({PANE: {"session": "s2"}})
        self.hook(session="s2", source="clear")
        self.assertEqual((self.record("main-session.json")["session_id"], self.record("main-session.json")["source"]),
                         ("s2", "clear"))
        self.set_panes({PANE: {"session": "s3", "name": "drover"}})
        self.hook(session="s3", source="compact")
        self.assertEqual(self.record("main-session.json")["session_id"], "s3")

    def test_refused_session_not_recorded(self) -> None:
        """没登记上（别的 pane 已经是 drover）：不写 main-session.json；在 orch workspace 里（编排者）：两样都不记"""
        self.write_block()
        self.set_panes({PANE: {"session": "s1"}, "w2:p1": {"session": "s2", "name": "drover"}})
        self.hook(session="s1")
        self.assertEqual(self.record("main-session.json"), {})
        (self.state / "main-rules.json").unlink()
        self.env["HERDR_WORKSPACE_ID"] = "w9"
        self.set_panes({PANE: {"session": "s1", "workspace_id": "w9"}})
        self.hook(session="s1")
        self.drover_json("main-register", rc=1, cwd=self.work)
        self.assertEqual((self.record("main-rules.json"), self.record("main-session.json")), ({}, {}))

    def test_codex_register_records_null_session(self) -> None:
        """Codex 主会话（不带 --hook，pane 里是 codex）：记下载入时的规则，main-session.json 的 session_id、source 是 null"""
        self.write_block()
        self.set_panes({PANE: {"session": "c1", "agent": "codex"}})
        out = self.drover_json("main-register", cwd=self.work)
        self.assertEqual(out["action"], "renamed")
        self.assertEqual(self.record("main-rules.json")["text"], self.BLOCK)
        session = self.record("main-session.json")
        self.assertEqual((session["session_id"], session["source"], session["pane_id"]), (None, None, PANE))

    def test_claude_register_keeps_hook_records(self) -> None:
        """Claude Code 主会话第一条消息时的兜底 main-register（不带 --hook）：不动 hook 记的 main-rules.json、
        main-session.json（再记会把载入时盖成之后的版本、session_id 盖成 null）"""
        self.write_block()
        self.hook(session="s1")
        rules, session = self.record("main-rules.json"), self.record("main-session.json")
        self.write_block(self.BLOCK.replace("第一条", "第一条（改了）"))
        self.assertEqual(self.drover_json("main-register", cwd=self.work)["action"], "already")
        self.assertEqual((self.record("main-rules.json"), self.record("main-session.json")), (rules, session))

    def test_claude_register_records_other_pane(self) -> None:
        """Claude Code 的兜底 main-register：main-session.json 记的不是这个 pane（hook 没登记上，记录停在别的 pane 上一个会话），
        或者根本没有记录 → 补写这个 pane，session_id、source 写 null（drover rollup 按 pane_id 认主会话）；main-rules.json 照旧不记"""
        self.write_block()
        (self.state / "main-session.json").write_text(
            json.dumps({"session_id": "old", "pane_id": "w1:p9", "source": "startup", "at": 1.0}))
        self.assertEqual(self.drover_json("main-register", cwd=self.work)["action"], "renamed")
        session = self.record("main-session.json")
        self.assertEqual((session["session_id"], session["source"], session["pane_id"]), (None, None, PANE))
        self.assertEqual(self.record("main-rules.json"), {})
        (self.state / "main-session.json").unlink()
        self.assertEqual(self.drover_json("main-register", cwd=self.work)["action"], "already")
        self.assertEqual(self.record("main-session.json")["pane_id"], PANE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
