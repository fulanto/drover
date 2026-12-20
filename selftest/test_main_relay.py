"""主会话读 rollup、转答复、收尾后关编排者 tab：Claude、Codex 主会话走同一套。

drover 只按自己命令做过的事记账：主会话用 drover rollup 读过这一版就算处理过（main-seen.json），watch --main 不再报它；
drover prompt 发给编排者成功就记已转答复（answered.json、时间线），不看主会话的聊天记录、不分宿主。主会话发给顶层编排者成功时，
返回里带 pending：除了这个任务，主会话还要处理的任务（看板路由分组是 main / user 的，同 board --json 的 group）。
编排者收尾完写"收尾：先别，已经收尾过了"（没有"，留 …"）、主会话用 drover rollup 读到这一版时，drover 关掉 orch.json 里记的
这个任务的编排者 tab，输出第一行告诉主会话结果；别人读、watch --main、看板都不关。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from selftest_support import DroverTestCase, rollup_digest

HOSTS = ("claude", "codex")
DONE = "先别，已经收尾过了"
PENDING_KEYS = {"slug", "name", "title", "status", "group", "reason", "ask"}
# 旧版（转达核对层）留在任务目录里的两个文件：新代码不读不写，升级后留在磁盘上也不影响
LEGACY_RELAY_FILE = "main-relay.json"
LEGACY_RELAY_LOCK = ".main-relay.lock"


class MainRelayTests(DroverTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pane = "w1:p1"
        (self.state / "main-session.json").write_text(json.dumps(
            {"session_id": None, "pane_id": self.pane, "source": "startup", "at": time.time()}))
        self.set_herdr_state({"agents": {}, "panes": {self.pane: {"name": "drover", "agent": "codex",
                                                                      "session": "main-s1", "present": True}},
                              "tabs": {"w1:main": {"workspace_id": "w1", "label": "main"},
                                       "w1:board": {"workspace_id": "w1", "label": "看板"}},
                              "worktrees": [], "worktree_root": str(self.home / ".herdr" / "worktrees")})

    def set_main_host(self, kind: str) -> None:
        """主会话 pane 里跑的是 claude 还是 codex（herdr 的 agent 和 agent_session）。"""
        state = self.herdr_state()
        state["panes"][self.pane].update({"agent": kind, "session": f"main-{kind}"})
        self.set_herdr_state(state)

    def task(self, slug: str, status: str = "等你决定", *, wrapup: str = None, parent: str = None,
             agent_status: str = "done", kind: str = "codex", tab: bool = True, age: float = 0) -> Path:
        """建一个任务：orch.json（tab_id 是 w2:t-<slug>，tab 记进假 herdr）、request.md、rollup.md（age 秒前写的），
        编排者 orch-<slug> 在假 herdr 里是 agent_status。"""
        d = self.state / slug
        d.mkdir()
        tab_id = f"w2:t-{slug}"
        (d / "orch.json").write_text(json.dumps(
            {"slug": slug, "name": f"orch-{slug}", "kind": kind, "default_kind": kind, "parent": parent,
             "workspace_id": "w2", "tab_id": tab_id if tab else None, "pane_id": f"w2:p-{slug}",
             "started": "12-20 09:00"}, ensure_ascii=False))
        (d / "request.md").write_text(f"标题：{slug} 标题\n\n## 目标\n{slug} 的目标\n")
        body = ("## 需要你决定\n- 选 A 还是 B\n" if status.startswith(("等你决定", "受阻")) else "## 结论\n- 做完了\n")
        (d / "rollup.md").write_text(f"# {slug}\n状态：{status}\n标题：{slug} 标题\n"
                                     + (f"收尾：{wrapup}\n" if wrapup else "") + "\n" + body)
        if age:
            t = time.time() - age
            os.utime(d / "rollup.md", (t, t))
        state = self.herdr_state()
        state["agents"][f"orch-{slug}"] = {"status": agent_status, "agent": kind, "pane_id": f"w2:p-{slug}"}
        if tab:
            state["tabs"][tab_id] = {"workspace_id": "w2", "label": slug}
            state["panes"][f"w2:p-{slug}"] = {"tab_id": tab_id, "workspace_id": "w2", "present": False}
        self.set_herdr_state(state)
        return d

    def main(self, *args: str, rc: int = 0):
        return self.drover(*args, rc=rc, env={"HERDR_ENV": "1", "HERDR_PANE_ID": self.pane})

    def other(self, *args: str, rc: int = 0):
        """编排者的 pane 里跑（不是登记的主会话）。"""
        return self.drover(*args, rc=rc, env={"HERDR_ENV": "1", "HERDR_PANE_ID": "w2:p-other"})

    def first_line(self, slug: str) -> str:
        return self.main("rollup", "--slug", slug).stdout.splitlines()[0]

    def watch_main(self) -> list:
        """watch --main 跑满 700 秒（假时间）：没读的 rollup 开头报一次、满 10 分钟再报一次。"""
        rc, evs, _ = self.watch("--main", "--interval", "30", "--timeout", "700")
        self.assertEqual(rc, 0, evs)
        return evs

    def tab_calls(self) -> list:
        return [call for call in self.herdr_calls() if call[:1] == ["tab"]]

    def timeline(self, d: Path) -> list:
        path = d / "timeline.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    # ---- 读过就算处理过

    def test_read_version_is_not_reported_again_for_both_hosts(self) -> None:
        """没读的"等你决定"：watch --main 开头报一次、满 10 分钟再报一次；主会话读过这一版以后跑满 700 秒一次都不报。
        Claude、Codex 主会话一样，不看聊天记录"""
        for kind in HOSTS:
            with self.subTest(host=kind):
                self.set_main_host(kind)
                slug = f"q-{kind}"
                self.task(slug)
                event = f"EVENT orch-{slug} rollup:等你决定"
                self.assertEqual(self.watch_main().count(event), 2)
                self.main("rollup", "--slug", slug)
                self.assertEqual(self.watch_main().count(event), 0)

    # ---- prompt 先送达、记已转答复、带待处理清单

    def test_prompt_after_read_delivers_and_records_answered_for_both_hosts(self) -> None:
        """主会话读过"等你决定"后 drover prompt 不带别的参数：送进编排者，返回只有送达结果和 pending，answered.json 记这一版的
        digest，时间线记 answered；看板把它算成"已转答复"。两种宿主一样"""
        for kind in HOSTS:
            with self.subTest(host=kind):
                self.set_main_host(kind)
                slug = f"a-{kind}"
                d = self.task(slug)
                self.main("rollup", "--slug", slug)
                result = json.loads(self.main("prompt", "--name", f"orch-{slug}", "--text", "用户原话：选 A").stdout)
                self.assertTrue(result["ok"], result)
                self.assertEqual(set(result), {"ok", "outcome", "status", "pending"})
                self.assertEqual(self.herdr_state()["prompts"][-1], [f"orch-{slug}", "用户原话：选 A"])
                answered = json.loads((d / "answered.json").read_text())
                self.assertEqual(answered["rollup_digest"], rollup_digest(d / "rollup.md"))
                self.assertEqual([e["head"] for e in self.timeline(d) if e["event"] == "answered"], ["用户原话：选 A"])
                board = {t["slug"]: t for t in json.loads(self.drover("board", "--json").stdout)["tasks"]}
                self.assertEqual((board[slug]["display_state"], board[slug]["answered_after_rollup"]), ("已转答复", True))

    def test_prompt_wrapup_sent_only_when_text_starts_with_wrapup(self) -> None:
        """时间线的 wrapup-sent（收尾请求）只按内容是不是以"收尾"开头记；answered 只带开头 20 个字，不存全文"""
        d = self.task("w", "完成")
        self.main("rollup", "--slug", "w")
        self.main("prompt", "--name", "orch-w", "--text", "用户原话：那收尾掉吧")
        self.main("prompt", "--name", "orch-w", "--text", "收尾")
        events = [(e["event"], e.get("head")) for e in self.timeline(d) if e["event"] in ("answered", "wrapup-sent")]
        self.assertEqual(events, [("answered", "用户原话：那收尾掉吧"), ("answered", "收尾"), ("wrapup-sent", None)])
        self.assertFalse(any("prompt" in e for e in self.timeline(d)))

    def test_legacy_relay_record_does_not_block_prompt_for_both_hosts(self) -> None:
        """旧版留下的记录（当前这一版记成 skipped、另一版 answered，还有锁文件）：主会话 drover prompt 不带别的参数，没读时
        （--text）、读过这一版之后（--file）都照常送进编排者、记 answered.json、退出码 0；旧记录原样留着，新代码不读不写。
        以前跑过跳过的那一版，再发补充会被拒、消息没送出。两种宿主一样"""
        for kind in HOSTS:
            with self.subTest(host=kind):
                self.set_main_host(kind)
                slug = f"legacy-{kind}"
                d = self.task(slug)
                digest = rollup_digest(d / "rollup.md")
                legacy = {"versions": {digest: {"status": "skipped", "read_at": time.time() - 60,
                                                "arrived_at": time.time() - 120, "session_id": f"main-{kind}"},
                                       "0" * 40: {"status": "answered", "read_at": time.time() - 3600}},
                          "calls": {}}
                (d / LEGACY_RELAY_FILE).write_text(json.dumps(legacy))
                (d / LEGACY_RELAY_LOCK).write_text("")
                prompt_file = self.home / f"prompt-{kind}.md"
                prompt_file.write_text("补充：读过之后再补一句\n")
                for step, source in (("unread", ("--text", "补充：没读也照送")), ("read", ("--file", str(prompt_file)))):
                    if step == "read":
                        self.main("rollup", "--slug", slug)
                    before = len(self.herdr_state().get("prompts", []))
                    result = json.loads(self.main("prompt", "--name", f"orch-{slug}", *source).stdout)
                    self.assertTrue(result["ok"], result)
                    self.assertEqual(len(self.herdr_state()["prompts"]), before + 1, step)
                    self.assertEqual(self.herdr_state()["prompts"][-1][0], f"orch-{slug}")
                    answered = json.loads((d / "answered.json").read_text())
                    self.assertEqual(answered["rollup_digest"], digest)
                self.assertEqual([e["head"] for e in self.timeline(d) if e["event"] == "answered"],
                                 ["补充：没读也照送", "补充：读过之后再补一句"])
                self.assertEqual(json.loads((d / LEGACY_RELAY_FILE).read_text()), legacy)
                self.assertEqual((d / LEGACY_RELAY_LOCK).read_text(), "")

    def test_prompt_returns_pending_for_main_session_only(self) -> None:
        """主会话发给顶层编排者成功：返回 pending，列出除这个任务以外主会话还要处理的（看板路由分组 main 在前、user 在后，
        同组按 rollup 旧的在前）：没读的完成、卡在确认框、等你决定还没转答复的；已转答复的、编排者在做的不列。
        别人发、发给 worker、发给子编排者都不带 pending；发给子编排者照样记 answered.json"""
        self.task("target", age=60)
        self.task("done-unread", "完成", age=7200)
        self.task("blocked", "进行中", agent_status="blocked", age=600)
        self.task("wait", age=3600)
        self.task("replied", age=1800)
        self.task("busy", "进行中", agent_status="working")
        self.task("sub", parent="target")
        for slug in ("target", "wait", "replied"):
            self.main("rollup", "--slug", slug)
        self.main("prompt", "--name", "orch-replied", "--text", "选 B")
        result = json.loads(self.main("prompt", "--name", "orch-target", "--text", "选 A").stdout)
        pending = result["pending"]
        self.assertEqual([(p["slug"], p["group"]) for p in pending],
                         [("done-unread", "main"), ("blocked", "main"), ("wait", "user")])
        self.assertTrue(all(set(p) == PENDING_KEYS for p in pending), pending)
        by_slug = {p["slug"]: p for p in pending}
        self.assertIn("未读", by_slug["done-unread"]["reason"])
        self.assertIn("卡在确认框", by_slug["blocked"]["reason"])
        self.assertEqual((by_slug["wait"]["reason"], by_slug["wait"]["ask"], by_slug["wait"]["status"],
                          by_slug["wait"]["title"], by_slug["wait"]["name"]),
                         (None, "看转达，回你的决定", "等你决定", "wait 标题", "orch-wait"))

        not_main = json.loads(self.other("prompt", "--name", "orch-target", "--text", "补一句").stdout)
        self.assertTrue(not_main["ok"])
        self.assertNotIn("pending", not_main)
        state = self.herdr_state()
        state["agents"]["w-worker"] = {"status": "idle", "agent": "codex", "pane_id": "w3:p1"}
        self.set_herdr_state(state)
        worker = json.loads(self.main("prompt", "--name", "w-worker", "--text", "接着做").stdout)
        self.assertTrue(worker["ok"])
        self.assertNotIn("pending", worker)
        sub = json.loads(self.main("prompt", "--name", "orch-sub", "--text", "子任务的答复").stdout)
        self.assertTrue(sub["ok"])
        self.assertNotIn("pending", sub)
        self.assertTrue((self.state / "sub" / "answered.json").exists())

    def test_pending_is_null_with_error_when_agent_list_fails(self) -> None:
        """送达以后取 agent 列表失败：照样是送达成功，pending 是 null，pending_error 写原因"""
        self.task("target")
        self.main("rollup", "--slug", "target")
        self.env.update(HERDR_ENV="1", HERDR_PANE_ID=self.pane)

        def broken(d) -> None:
            def fail():
                raise d.DroverError("herdr 连不上（herdr agent list 失败）")
            d.board_agents = fail
        out = self.drover_in_process("prompt", "--name", "orch-target", "--text", "选 A", setup=broken)
        result = json.loads(out.stdout)
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["pending"])
        self.assertIn("herdr 连不上", result["pending_error"])

    # ---- 收尾完关编排者 tab

    def test_done_wrapup_read_closes_only_this_orch_tab_for_both_hosts(self) -> None:
        """"收尾：先别，已经收尾过了"的完成，主会话读到：关 orch.json 里记的这个任务的 tab（主会话、看板、别的任务的 tab 和
        worker 的 pane 不动），输出第一行说关了，wrapup-tab-close.json 记 closed，时间线记 orch-tab-closed；再读第一行说之前已关、
        不再调 herdr。Claude、Codex 主会话一样"""
        state = self.herdr_state()
        state["panes"]["w3:p1"] = {"workspace_id": "w3", "agent": "codex", "name": "w-x", "present": True}
        self.set_herdr_state(state)
        self.task("keep", "进行中", agent_status="working")
        for kind in HOSTS:
            with self.subTest(host=kind):
                self.set_main_host(kind)
                slug = f"done-{kind}"
                d = self.task(slug, "完成", wrapup=DONE)
                tab = f"w2:t-{slug}"
                before = len(self.tab_calls())
                self.assertEqual(self.first_line(slug), f"# 收尾已完成，编排者 tab {tab} 已关，主会话不用再关")
                state = self.herdr_state()
                self.assertNotIn(tab, state["tabs"])
                self.assertTrue({"w1:main", "w1:board", "w2:t-keep"} <= set(state["tabs"]))
                self.assertIn("w3:p1", state["panes"])
                self.assertEqual(self.tab_calls()[before:], [["tab", "get", tab], ["tab", "close", tab]])
                marker = json.loads((d / "wrapup-tab-close.json").read_text())
                self.assertEqual((marker["tab_id"], marker["status"]), (tab, "closed"))
                self.assertEqual([(e["tab_id"], e["status"]) for e in self.timeline(d) if e["event"] == "orch-tab-closed"],
                                 [(tab, "closed")])
                self.assertEqual(self.first_line(slug), f"# 收尾已完成，编排者 tab {tab} 之前已关，主会话不用再关")
                self.assertEqual(len(self.tab_calls()), before + 2)

    def test_left_ready_summary_unfinished_and_sub_orch_do_not_close(self) -> None:
        """不关：收尾做完但"留 …"的、只写了"收尾：可以"的、没写收尾行的完成、还没完成的、子编排者的；输出没有那一行"""
        cases = {"left": ("完成", f"{DONE}，留 1 个 worktree", None), "ready": ("完成", "可以", None),
                 "summary": ("完成", None, None), "unfinished": ("进行中", DONE, None),
                 "sub": ("完成", DONE, "left")}
        for slug, (status, wrapup, parent) in cases.items():
            self.task(slug, status, wrapup=wrapup, parent=parent)
        for slug in cases:
            with self.subTest(slug=slug):
                self.assertFalse(self.first_line(slug).startswith("# 收尾已完成"))
        self.assertEqual(self.tab_calls(), [])
        self.assertTrue({f"w2:t-{slug}" for slug in cases} <= set(self.herdr_state()["tabs"]))

    def test_left_then_cleaned_rewrite_closes_on_next_main_read(self) -> None:
        """收尾时留了东西（"已经收尾过了，留 …"）：主会话读到不关、不写 wrapup-tab-close.json；之后用户说清理、编排者清完改写成
        "已经收尾过了"（没有留），主会话再读这一版就关，前一版没关不挡这一次"""
        d = self.task("d", "完成", wrapup=f"{DONE}，留 1 个 worktree")
        self.assertFalse(self.first_line("d").startswith("# 收尾已完成"))
        self.assertFalse((d / "wrapup-tab-close.json").exists())
        self.assertEqual(self.tab_calls(), [])
        (d / "rollup.md").write_text(f"# d\n状态：完成\n标题：d 标题\n收尾：{DONE}\n\n## 结论\n- 清完了\n")
        self.assertEqual(self.first_line("d"), "# 收尾已完成，编排者 tab w2:t-d 已关，主会话不用再关")
        self.assertNotIn("w2:t-d", self.herdr_state()["tabs"])
        self.assertEqual(json.loads((d / "wrapup-tab-close.json").read_text())["status"], "closed")

    def test_non_main_read_does_not_close_then_main_read_does(self) -> None:
        """编排者（别的 pane）读收尾完成的 rollup：照样输出、开头说不是主会话，不关 tab；主会话读才关"""
        self.task("d", "完成", wrapup=DONE)
        out = self.other("rollup", "--slug", "d").stdout.splitlines()
        self.assertTrue(out[0].startswith("# 不是主会话"), out[0])
        self.assertFalse(any(line.startswith("# 收尾已完成") for line in out))
        self.assertEqual(self.tab_calls(), [])
        self.assertEqual(self.first_line("d"), "# 收尾已完成，编排者 tab w2:t-d 已关，主会话不用再关")

    def test_missing_tab_counts_as_closed_and_null_tab_tells_user(self) -> None:
        """tab 已经不在：算关过（already_gone），只查一次；orch.json 没记 tab（null）：告诉主会话让用户自己关，不调 herdr"""
        gone = self.task("gone", "完成", wrapup=DONE)
        state = self.herdr_state()
        del state["tabs"]["w2:t-gone"]
        self.set_herdr_state(state)
        self.assertEqual(self.first_line("gone"), "# 收尾已完成，编排者 tab w2:t-gone 已经不在了，主会话不用再关")
        self.assertEqual(json.loads((gone / "wrapup-tab-close.json").read_text())["status"], "already_gone")
        self.assertEqual(self.first_line("gone"), "# 收尾已完成，编排者 tab w2:t-gone 之前已关，主会话不用再关")
        self.assertEqual(self.tab_calls(), [["tab", "get", "w2:t-gone"]])
        null = self.task("null", "完成", wrapup=DONE, tab=False)
        self.assertEqual(self.first_line("null"),
                         "# 收尾已完成，但 orch.json 没记编排者的 tab：告诉用户在 herdr 里自己关掉这个编排者的 tab")
        self.assertFalse((null / "wrapup-tab-close.json").exists())
        self.assertEqual(len(self.tab_calls()), 1)

    def test_herdr_failure_retries_only_on_next_main_read(self) -> None:
        """herdr 一时失败：第一行带 herdr 的错误、不写 wrapup-tab-close.json；之后 watch --main、看板都不关，主会话下次读才再试"""
        d = self.task("d", "完成", wrapup=DONE)
        state = self.herdr_state()
        state["server"] = "stopped"
        self.set_herdr_state(state)
        line = self.first_line("d")
        self.assertTrue(line.startswith("# 收尾已完成，关编排者 tab w2:t-d 没关成（server_not_running："), line)
        self.assertTrue(line.endswith("），下次读这份 rollup 会再试"), line)
        self.assertFalse((d / "wrapup-tab-close.json").exists())
        state = self.herdr_state()
        del state["server"]
        self.set_herdr_state(state)
        self.watch_main()
        self.drover("board", "--json")
        self.assertIn("w2:t-d", self.herdr_state()["tabs"])
        self.assertEqual([call for call in self.tab_calls() if call[1] == "close"], [])
        self.assertEqual(self.first_line("d"), "# 收尾已完成，编排者 tab w2:t-d 已关，主会话不用再关")
