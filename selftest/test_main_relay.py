"""主会话转达回放：读过、实际转达、版本和会话边界分别验证。"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from selftest_support import DroverTestCase


class MainRelayTests(DroverTestCase):
    FINAL_FIELDS = ("目标", "结论", "改了什么", "提交", "验证", "对外接口变更", "数据库变更", "配置", "上线", "未决", "下一步")

    def setUp(self) -> None:
        super().setUp()
        self.session = "main-s1"
        self.pane = "w1:p1"
        (self.state / "main-session.json").write_text(json.dumps(
            {"session_id": None, "pane_id": self.pane, "source": "startup", "at": time.time()}))
        self.set_herdr_state({"agents": {}, "panes": {self.pane: {"name": "drover", "agent": "codex",
                                                                      "session": self.session, "present": True}},
                              "worktrees": [], "worktree_root": str(self.home / ".herdr" / "worktrees")})
        self.transcript_dir = self.home / ".codex" / "sessions" / "2026" / "12" / "18"
        self.transcript_dir.mkdir(parents=True)
        self.transcript = self.transcript_dir / f"rollout-000-{self.session}.jsonl"
        self.transcript.write_text("")

    def task(self, slug: str, title: str, status: str = "等你决定", kind: str = "codex") -> Path:
        directory = self.state / slug
        directory.mkdir()
        (directory / "orch.json").write_text(json.dumps(
            {"slug": slug, "name": f"orch-{slug}", "kind": kind, "default_kind": kind, "parent": None,
             "workspace_id": "w1", "tab_id": "w1:t1", "pane_id": "w1:p2", "started": "12-18 09:00"}))
        (directory / "request.md").write_text(f"标题：{title}\n\n## 目标\n{title} 的目标\n")
        (directory / "rollup.md").write_text(
            f"# {slug}\n状态：{status}\n标题：{title}\n\n## 需要你决定\n- {title}\n")
        state = self.herdr_state()
        state.setdefault("agents", {})[f"orch-{slug}"] = {"status": "done", "agent": "codex",
                                                            "pane_id": f"w1:{slug}"}
        self.set_herdr_state(state)
        return directory

    def orch_tab(self, slug: str, tab: str = "w1:t1") -> None:
        state = self.herdr_state()
        tabs = state.setdefault("tabs", {})
        tabs[tab] = {"workspace_id": "w1", "label": slug}
        tabs.setdefault("w1:main", {"workspace_id": "w1", "label": "main"})
        tabs.setdefault("w1:board", {"workspace_id": "w1", "label": "board"})
        self.set_herdr_state(state)

    def wrapup_request(self, slug: str, event: str = "wrapup-sent") -> None:
        path = self.state / slug / "timeline.jsonl"
        path.write_text(json.dumps({"at": time.time() - 1, "logged": time.time(), "event": "start",
                                    "source": "orch-start"}) + "\n" +
                        json.dumps({"at": time.time() - 0.5, "logged": time.time(), "event": event,
                                    "source": "prompt" if event == "wrapup-sent" else "board"}) + "\n")

    def finish(self, directory: Path, title: str, wrapup: str = "先别，已经收尾过了") -> None:
        directory.joinpath("rollup.md").write_text(
            f"# {directory.name}\n状态：完成\n标题：{title}\n目标：{title} 目标\n收尾：{wrapup}\n\n## 交付\n- 已完成\n")

    def set_main_host(self, kind: str, session: str) -> None:
        state = self.herdr_state()
        state["panes"][self.pane].update({"agent": kind, "session": session, "present": True})
        self.set_herdr_state(state)
        self.session = session
        if kind == "codex":
            directory = self.home / ".codex" / "sessions" / "2026" / "12" / "18"
            name = f"rollout-{session}.jsonl"
        else:
            directory = self.home / ".claude" / "projects" / "main"
            name = f"{session}.jsonl"
        directory.mkdir(parents=True, exist_ok=True)
        self.transcript = directory / name
        self.transcript.write_text("")

    @classmethod
    def final_body(cls, target: str, conclusion: str = "完成") -> str:
        values = {
            "目标": target,
            "结论": conclusion,
            "改了什么": "统一完成正文结构",
            "提交": "无（未要求提交）",
            "验证": "selftest → 通过",
            "对外接口变更": "无（只改转达模板）",
            "数据库变更": "无（未改数据库）",
            "配置": "无（不需要配置）",
            "上线": "无，随常规发布",
            "未决": "无",
            "下一步": "无",
        }
        return "\n".join([f"【转达】目标：{values['目标']}"]
                           + [f"{field}：{values[field]}" for field in cls.FINAL_FIELDS[1:]])

    @classmethod
    def body_fields(cls, body: str) -> list[str]:
        return [line.split("：", 1)[0].removeprefix("【转达】") for line in body.splitlines()]

    def append_final_body(self, kind: str, body: str) -> None:
        if kind == "codex":
            self.append({"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": body}})
        else:
            self.append({"type": "assistant", "message": {"stop_reason": "end_turn",
                       "content": [{"type": "text", "text": body}]}})

    def main(self, *args: str, rc: int = 0):
        return self.drover(*args, rc=rc, env={"HERDR_ENV": "1", "HERDR_PANE_ID": self.pane})

    def append(self, *records: dict) -> None:
        with self.transcript.open("a") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    @staticmethod
    def question(title: str, call_id: str) -> tuple[dict, dict]:
        return ({"type": "response_item", "payload": {"type": "function_call",
                "name": "request_user_input_async", "call_id": call_id,
                "arguments": json.dumps({"questions": [{"title": title, "options": ["A", "B"]}]})}},
                {"type": "response_item", "payload": {"type": "function_call_output",
                "call_id": call_id, "output": json.dumps({"accepted": True})}})

    def relay_state(self, slug: str) -> dict:
        return json.loads((self.state / slug / "main-relay.json").read_text())

    def latest_version(self, slug: str) -> dict:
        versions = self.relay_state(slug)["versions"].values()
        return max(versions, key=lambda version: version.get("read_at", 0))

    def version_digest(self, slug: str) -> str:
        return self.latest_version(slug)["digest"]

    def cli_digest(self, slug: str) -> str:
        output = self.main_rollup("--slug", slug, "--with-digest").stdout
        match = re.search(r"^# 本版 digest（内部）：([0-9a-f]+)$", output, re.MULTILINE)
        self.assertIsNotNone(match, output)
        return match.group(1)

    def watch_events(self) -> list[str]:
        result = self.main("watch", "--main", "--until-event", "--interval", "0.2", "--timeout", "1")
        return [line.split(" @")[0] for line in result.stdout.splitlines() if line.startswith("EVENT ")]

    def test_digest_is_opt_in_and_matches_rollup_cli_output(self) -> None:
        """默认 rollup 输出不带内部值，显式 opt-in 才能为后续 relay 取本版 digest。"""
        self.task("digest", "Digest 任务")
        plain = self.main_rollup("--slug", "digest").stdout
        self.assertNotIn("本版 digest", plain)
        with_digest = self.main_rollup("--slug", "digest", "--with-digest").stdout
        self.assertEqual(self.cli_digest("digest"), self.latest_version("digest")["digest"])
        self.assertIn("状态：等你决定", with_digest)

    def test_cli_digest_drives_supplement_and_stale_rejection(self) -> None:
        """完整 CLI 回放只从 rollup 输出取值，覆盖补充与改版旧值拦截。"""
        directory = self.task("cli", "CLI 版本任务", "进行中")
        current = self.cli_digest("cli")
        supplement = self.main("prompt", "--name", "orch-cli", "--purpose", "supplement",
                               "--digest", current, "--text", "ADS 补充")
        self.assertEqual(json.loads(supplement.stdout)["relay_action"]["status"], "supplemented")
        directory.joinpath("rollup.md").write_text(
            "# cli\n状态：进行中\n标题：CLI 版本任务\n\n## 当前进度\n- 新版\n")
        updated = self.cli_digest("cli")
        self.assertNotEqual(current, updated)
        stale = self.main("prompt", "--name", "orch-cli", "--purpose", "supplement",
                          "--digest", current, "--text", "迟到补充", rc=1)
        result = json.loads(stale.stdout)
        self.assertFalse(result["ok"])
        self.assertIn("旧版", result["relay_action"]["reason"])

    def test_prompt_purpose_and_global_next(self) -> None:
        """补充、队列和优先级走真实 CLI，watch 的 EVENT 只作唤醒信号。"""
        self.task("ads", "ADS 补充", "进行中")
        blocked = self.task("cleanisp", "CleanISP 待决", "受阻")
        decision = self.task("second", "第二待决")
        complete = self.task("done", "已完成", "完成")
        for slug in ("ads", "cleanisp", "second", "done"):
            self.main_rollup("--slug", slug)

        first_events = self.watch_events()
        self.assertTrue(any("rollup:受阻" in event for event in first_events), first_events)
        supplement = self.main("prompt", "--name", "orch-ads", "--purpose", "supplement",
                               "--digest", self.version_digest("ads"), "--text", "补充日志已核对")
        result = json.loads(supplement.stdout)
        self.assertEqual(result["purpose"], "supplement")
        self.assertEqual(result["relay_action"]["status"], "supplemented")
        second_supplement = self.main("prompt", "--name", "orch-ads", "--purpose", "supplement",
                                     "--digest", self.version_digest("ads"), "--text", "第二次补充")
        self.assertEqual(json.loads(second_supplement.stdout)["relay_action"]["status"], "supplemented")
        prompts = self.herdr_state().get("prompts", [])
        self.assertEqual([item[1] for item in prompts[-2:]], ["补充日志已核对", "第二次补充"])
        self.assertFalse((self.state / "ads" / "answered.json").exists())

        current = self.main("relay", "--next")
        self.assertEqual(json.loads(current.stdout)["current"]["slug"], "cleanisp")
        blocked_queue = self.main("relay", "--queue", "--slug", "cleanisp",
                                  "--digest", self.version_digest("cleanisp"), rc=1)
        blocked_result = json.loads(blocked_queue.stdout)
        self.assertFalse(blocked_result["ok"])
        self.assertIn("只有待决事项可以排队", blocked_result["relay_action"]["reason"])
        queued = self.main("relay", "--queue", "--slug", "second",
                           "--digest", self.version_digest("second"))
        self.assertEqual(json.loads(queued.stdout)["relay_action"]["status"], "queued")
        self.assertEqual(json.loads(self.main("relay", "--next").stdout)["current"]["slug"], "cleanisp")
        skipped = self.main("relay", "--skip", "--slug", "cleanisp",
                            "--digest", self.version_digest("cleanisp"))
        self.assertEqual(json.loads(skipped.stdout)["relay_action"]["status"], "skipped")
        next_item = json.loads(self.main("relay", "--next").stdout)
        self.assertEqual(next_item["current"]["slug"], "second")
        self.assertEqual(next_item["remaining"], 1)
        self.assertEqual(json.loads(self.main("relay", "--next").stdout)["current"]["slug"], "second")
        self.assertNotIn("CleanISP", json.dumps(next_item["current"]))
        self.assertNotEqual(blocked, decision)
        self.assertTrue(complete.is_dir())

    def test_real_question_and_body_then_answer_reject_and_skip(self) -> None:
        """真实 request_user_input_async + accepted 和最终正文分别关联本版，动作语义互不混淆。"""
        self.task("cleanisp", "CleanISP")
        self.task("other", "另一个待决")
        body_task = self.task("body", "正文任务", "完成")
        (body_task / "rollup.md").write_text(
            "# body\n状态：完成\n标题：正文任务\n目标：正文任务目标\n\n## 交付\n- 已完成\n")
        self.main_rollup("--slug", "cleanisp")
        self.main_rollup("--slug", "other")
        self.main_rollup("--slug", "body")
        digest = self.version_digest("cleanisp")
        self.append(*self.question("CleanISP等你决定：采用方案 A；另有：另一个待决的脚注", "clean-call"))
        self.watch_events()
        relayed = self.latest_version("cleanisp")
        self.assertEqual(relayed["status"], "relayed")
        answer = self.main("prompt", "--name", "orch-cleanisp", "--purpose", "answer",
                           "--digest", digest, "--text", "按方案 A 处理")
        answer_result = json.loads(answer.stdout)
        self.assertEqual(answer_result["relay_action"]["status"], "answered")
        self.assertEqual(json.loads((self.state / "cleanisp" / "answered.json").read_text())["rollup_digest"], digest)

        other_digest = self.version_digest("other")
        body_digest = self.version_digest("body")
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：正文任务目标\n另有：另一个待决"}})
        self.watch_events()
        self.assertEqual(self.latest_version("body")["status"], "relayed")
        rejected = self.main("prompt", "--name", "orch-other", "--purpose", "reject",
                             "--digest", other_digest, "--text", "打回并补充证据")
        self.assertEqual(json.loads(rejected.stdout)["relay_action"]["status"], "rejected")
        self.assertFalse((self.state / "other" / "answered.json").exists())
        self.assertNotEqual(body_digest, other_digest)

        self.task("skip", "跳过项")
        self.main_rollup("--slug", "skip")
        skip_digest = self.version_digest("skip")
        skipped = self.main("relay", "--skip", "--slug", "skip", "--digest", skip_digest)
        self.assertEqual(json.loads(skipped.stdout)["relay_action"]["status"], "skipped")
        self.assertEqual(self.latest_version("skip")["status"], "skipped")

    def test_late_duplicate_and_old_actions_are_idempotent(self) -> None:
        """迟到、重复和改版行动按当前 digest 处理，重启读取不会重复转达。"""
        directory = self.task("versioned", "版本任务")
        self.main_rollup("--slug", "versioned")
        old_digest = self.version_digest("versioned")
        (directory / "rollup.md").write_text("# versioned\n状态：等你决定\n标题：版本任务\n\n## 需要你决定\n- 新版\n")
        self.main_rollup("--slug", "versioned")
        new_digest = self.version_digest("versioned")
        self.assertNotEqual(old_digest, new_digest)
        self.append(*self.question("版本任务", "late-old"))
        self.watch_events()
        self.assertEqual(self.latest_version("versioned")["status"], "read")
        stale = self.main("relay", "--skip", "--slug", "versioned", "--digest", old_digest, rc=1)
        self.assertIn("拒绝处理旧版行动", stale.stdout)
        self.append(*self.question("版本任务等你决定：新版", "new-call"))
        self.watch_events()
        self.assertEqual(self.latest_version("versioned")["status"], "relayed")
        again = self.watch_events()
        self.assertFalse(any("relay" in event for event in again), again)

    def test_no_session_read_is_kept_until_session_binds(self) -> None:
        """主登记文件没有 session 时仍保留读记录，后来绑定新 session 从文件尾开始。"""
        directory = self.task("no-session", "无会话任务")
        state = self.herdr_state()
        state["panes"][self.pane]["session"] = ""
        self.set_herdr_state(state)
        self.main_rollup("--slug", "no-session")
        self.assertEqual(json.loads(self.main("relay", "--next").stdout)["current"]["slug"], "no-session")

        state = self.herdr_state()
        state["panes"][self.pane]["session"] = self.session
        self.set_herdr_state(state)
        self.transcript.write_text(json.dumps(self.question("无会话任务", "late" )[0], ensure_ascii=False) + "\n")
        self.watch_events()
        self.assertEqual(self.latest_version("no-session")["status"], "read")
        self.append(*self.question("无会话任务", "current"))
        self.watch_events()
        self.assertEqual(self.latest_version("no-session")["status"], "relayed")
        self.assertTrue(directory.is_dir())

    def test_read_interrupt_resume_and_exact_task_association(self) -> None:
        """send-main / read 只触发提醒，真实 call 或第一行正文才完成当前版本。"""
        self.task("task-a", "收录调整")
        self.task("task-b", "发布调整")
        self.main_rollup("--slug", "task-a")
        self.main_rollup("--slug", "task-b")

        # 另一个任务的正文带有 task-a 的脚注，不能让 task-a 变成已转达。
        self.append({"type": "response_item", "payload": {"type": "message", "role": "assistant",
                       "content": [{"type": "output_text", "text": "【转达】发布调整等你决定：选 B\n另有：收录调整"}]}})
        self.drover("watch", "--main", "--until-event", "--interval", "0.2", "--timeout", "1")
        a_version = self.relay_state("task-a")["versions"].popitem()[1]
        self.assertEqual(a_version["status"], "read")
        self.assertEqual(a_version.get("calls"), {})

        # 被中断后再次唤醒仍提醒，真实提问需匹配当前任务标题和同 call_id accepted。
        self.append(*self.question("发布调整", "b-call"))
        self.drover("watch", "--main", "--until-event", "--interval", "0.2", "--timeout", "1")
        b_version = next(iter(self.relay_state("task-b")["versions"].values()))
        self.assertEqual(b_version["status"], "relayed")
        a_version = next(iter(self.relay_state("task-a")["versions"].values()))
        self.assertEqual(a_version["status"], "read")

        # 当前会话中明确的 task-a 正文才完成 task-a，脚注不参与匹配。
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】收录调整等你决定：选 A"}})
        self.drover("watch", "--main", "--until-event", "--interval", "0.2", "--timeout", "1")
        self.assertEqual(next(iter(self.relay_state("task-a")["versions"].values()))["status"], "relayed")

    def test_old_version_and_session_never_prove_new_version(self) -> None:
        directory = self.task("task-v", "版本决策")
        self.main_rollup("--slug", "task-v")
        old_records = self.question("版本决策", "old")
        self.append(*old_records)

        # 改版后读时游标在旧记录之后，旧记录不能证明新版。
        (directory / "rollup.md").write_text("# task-v\n状态：等你决定\n标题：版本决策\n\n## 需要你决定\n- 新版问题\n")
        self.main_rollup("--slug", "task-v")
        self.drover("watch", "--main", "--until-event", "--interval", "0.2", "--timeout", "1")
        version = self.latest_version("task-v")
        self.assertEqual(version["status"], "read")

        # 会话切换时先写入旧内容，绑定新 session 从文件尾开始。
        self.session = "main-s2"
        self.transcript = self.transcript_dir / f"rollout-001-{self.session}.jsonl"
        self.transcript.write_text(json.dumps(old_records[0], ensure_ascii=False) + "\n")
        state = self.herdr_state()
        state["panes"][self.pane]["session"] = self.session
        self.set_herdr_state(state)
        self.drover("watch", "--main", "--until-event", "--interval", "0.2", "--timeout", "1")
        version = self.latest_version("task-v")
        self.assertEqual(version["status"], "read")
        self.append(*self.question("版本决策等你决定：新版问题", "new"))
        self.drover("watch", "--main", "--until-event", "--interval", "0.2", "--timeout", "1")
        version = self.latest_version("task-v")
        self.assertEqual(version["status"], "relayed")
        self.assertEqual(version["session_id"], self.session)

    def test_unread_candidate_and_supplement_keep_pending_state(self) -> None:
        """未读的新版本仍是待审候选，补充记录时间但不关闭原待办。"""
        ads = self.task("ads", "ADS", "进行中")
        self.main_rollup("--slug", "ads")
        cleanisp = self.task("cleanisp", "CleanISP")
        cleanisp_digest = self.version_digest("cleanisp") if (self.state / "cleanisp" / "main-relay.json").exists() else None
        self.assertIsNone(cleanisp_digest)
        current = json.loads(self.main("relay", "--next").stdout)
        self.assertEqual(current["current"]["slug"], "cleanisp")
        self.assertTrue(current["current"]["unread"])
        self.assertFalse((self.state / "cleanisp" / "main-relay.json").exists())
        ads_digest = self.version_digest("ads")
        supplement = self.main("prompt", "--name", "orch-ads", "--purpose", "supplement",
                               "--digest", ads_digest, "--text", "第二次补充")
        self.assertEqual(json.loads(supplement.stdout)["relay_action"]["status"], "supplemented")
        self.assertEqual(self.latest_version("ads")["status"], "read")
        self.assertTrue(self.latest_version("ads").get("supplemented_at"))

    def test_batch_final_body_and_idle_recovery(self) -> None:
        """批量最终正文按每条目标关联，读后中断只在主机空闲时恢复。"""
        first = self.task("first", "第一项", "完成")
        second = self.task("second", "第二项", "完成")
        for slug, target in (("first", "第一项目标"), ("second", "第二项目标")):
            path = self.state / slug / "rollup.md"
            path.write_text(f"# {slug}\n状态：完成\n标题：{slug}\n目标：{target}\n\n## 结论\n- 已完成\n")
            self.main_rollup("--slug", slug)
        state = self.herdr_state()
        state["panes"][self.pane]["status"] = "working"
        self.set_herdr_state(state)
        self.assertFalse(any("rollup:" in event for event in self.watch_events()))
        state = self.herdr_state()
        state["panes"][self.pane]["status"] = "idle"
        self.set_herdr_state(state)
        self.assertTrue(any("rollup:完成" in event for event in self.watch_events()))
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：第一项目标\n已完成。\n目标：第二项目标\n已完成。\n其他待决：第三项"}})
        self.watch_events()
        self.assertEqual(self.latest_version("first")["status"], "relayed")
        self.assertEqual(self.latest_version("second")["status"], "relayed")

    def test_codex_and_claude_completion_bodies_share_field_order(self) -> None:
        """Codex 和 Claude 的完成正文都按公共结果汇总字段顺序转达。"""
        for kind in ("codex", "claude"):
            self.set_main_host(kind, f"main-{kind}")
            slug = f"body-{kind}"
            target = f"{kind} 完成目标"
            self.task(slug, target, "完成", kind=kind)
            (self.state / slug / "rollup.md").write_text(
                f"# {slug}\n状态：完成\n标题：{target}\n目标：{target}\n\n## 结论\n- 已完成\n")
            self.main_rollup("--slug", slug)
            body = self.final_body(target)
            self.append_final_body(kind, body)
            self.watch_events()
            self.assertEqual(self.latest_version(slug)["status"], "relayed")
            self.assertEqual(self.body_fields(body), list(self.FINAL_FIELDS))
            self.assertTrue(all(line.split("：", 1)[1] for line in body.splitlines()))
            self.assertNotIn("收尾完成", body)

    def test_blocked_completion_body_keeps_target_association(self) -> None:
        """受阻完成正文沿用字段顺序，并且只关联当前目标。"""
        target = "受阻目标"
        self.task("blocked-body", target, "受阻")
        (self.state / "blocked-body" / "rollup.md").write_text(
            "# blocked-body\n状态：受阻\n标题：受阻目标\n目标：受阻目标\n\n## 需要你决定\n- 等待环境处理\n")
        self.main_rollup("--slug", "blocked-body")
        body = self.final_body(target, "受阻：等待环境处理")
        self.append_final_body("codex", body)
        self.watch_events()
        self.assertEqual(self.latest_version("blocked-body")["status"], "relayed")
        self.assertEqual(self.body_fields(body), list(self.FINAL_FIELDS))

    def test_unrelayed_completion_stays_out_of_wrapup_and_does_not_close_tab(self) -> None:
        """未收到完成正文时不进入自动收尾，也不关闭任务 tab。"""
        self.task("unrelayed", "未转达完成", "完成")
        self.main_rollup("--slug", "unrelayed")
        board = json.loads(self.main("board", "--json").stdout)
        self.assertNotIn("unrelayed", board.get("wrapup_ready", []))
        self.assertFalse(any(call[:2] == ["tab", "close"] for call in self.herdr_calls()))

    def test_stale_explicit_answer_is_rejected_before_delivery(self) -> None:
        """带 digest 的旧版答复在 deliver 前拒绝，不能把错误决定发给编排者。"""
        directory = self.task("stale", "旧版任务")
        self.main_rollup("--slug", "stale")
        old_digest = self.version_digest("stale")
        directory.joinpath("rollup.md").write_text(
            "# stale\n状态：等你决定\n标题：旧版任务\n\n## 需要你决定\n- 新版问题\n")
        self.main_rollup("--slug", "stale")
        before = len(self.herdr_state().get("prompts", []))
        rejected = self.main("prompt", "--name", "orch-stale", "--purpose", "answer",
                             "--digest", old_digest, "--text", "旧版决定", rc=1)
        result = json.loads(rejected.stdout)
        self.assertFalse(result["ok"])
        self.assertIn("旧版", result["relay_action"]["reason"])
        self.assertEqual(len(self.herdr_state().get("prompts", [])), before)

    def test_skip_after_real_relay_preserves_evidence(self) -> None:
        """跳过已转达的待决保留转达证据，并让下一项立即可问。"""
        self.task("first", "第一待决")
        self.task("next", "下一待决")
        self.main_rollup("--slug", "first")
        self.main_rollup("--slug", "next")
        digest = self.version_digest("first")
        self.append(*self.question("第一待决等你决定：选择 A", "skip-call"))
        self.watch_events()
        before = self.latest_version("first")
        self.assertEqual(before["status"], "relayed")
        skipped = self.main("relay", "--skip", "--slug", "first", "--digest", digest)
        self.assertEqual(json.loads(skipped.stdout)["relay_action"]["status"], "skipped")
        after = self.latest_version("first")
        self.assertTrue(after.get("was_relayed"))
        self.assertEqual(after.get("call_id"), "skip-call")

    def test_completed_body_accepts_fixed_title_shorthand(self) -> None:
        """完成正文的固定任务标题简写能关联当前版本，而不是只认完整目标行。"""
        directory = self.task("title-short", "重做首页证据块", "进行中")
        directory.joinpath("request.md").write_text("标题：重做首页证据块\n@仓库：cleanisp\n")
        directory.joinpath("rollup.md").write_text(
            "# title-short\n状态：完成\n标题：重做首页证据块\n"
            "目标：在 cleanisp 首页仅重做指定证据块右侧的内容和结构，保留左侧文字。\n"
            "收尾：先别，已经收尾过了\n\n## 交付\n- 已完成\n")
        self.main_rollup("--slug", "title-short")
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：重做 CleanISP 首页证据块\n已收尾并清理完成"}})
        self.watch_events()
        self.assertEqual(self.latest_version("title-short")["status"], "relayed")
        self.assertFalse(any("title-short rollup:完成" in event for event in self.watch_events()))

    def test_completed_body_title_shorthand_stays_ambiguous(self) -> None:
        """两个任务共用固定标题时，简写正文不能互相认领。"""
        first = self.task("same-title-a", "同一个标题", "进行中")
        second = self.task("same-title-b", "同一个标题", "进行中")
        for directory in (first, second):
            directory.joinpath("rollup.md").write_text(
                f"# {directory.name}\n状态：完成\n标题：同一个标题\n"
                f"目标：{directory.name} 的完整目标\n收尾：先别，已经收尾过了\n\n## 交付\n- 已完成\n")
            self.main_rollup("--slug", directory.name)
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：同一个标题\n已收尾并清理完成"}})
        self.watch_events()
        self.assertEqual(self.latest_version("same-title-a")["status"], "read")
        self.assertEqual(self.latest_version("same-title-b")["status"], "read")

    def test_record_answered_preserves_real_wrapup_prompt_and_rejects_negative(self) -> None:
        """真实 ads / cisp 用户原话写入完整 prompt，并只为明确命令补 wrapup-sent。"""
        ads = self.task("ads-prompt", "排查录音语言缺失", "进行中")
        cisp = self.task("cisp-prompt", "重做首页证据块", "进行中")
        module = self.load_drover()
        ads_text = "用户原话：排查录音语言缺失:收尾,已经发布到线上"
        cisp_text = "用户原话：那收尾掉吧。请按收尾流程"
        module.record_answered("orch-ads-prompt", ads_text)
        module.record_answered("orch-cisp-prompt", cisp_text)
        for directory, text in ((ads, ads_text), (cisp, cisp_text)):
            events = [json.loads(line) for line in (directory / "timeline.jsonl").read_text().splitlines()]
            answered = next(item for item in events if item["event"] == "answered")
            self.assertEqual(answered["prompt"], text)
            self.assertTrue(any(item["event"] == "wrapup-sent" for item in events))

        negative = self.task("negative-prompt", "排查录音语言缺失", "进行中")
        negative_text = "用户原话：排查录音语言缺失:先别收尾，先核实线上"
        module.record_answered("orch-negative-prompt", negative_text)
        events = [json.loads(line) for line in (negative / "timeline.jsonl").read_text().splitlines()]
        self.assertFalse(any(item["event"] == "wrapup-sent" for item in events))

    def test_read_explicit_wrapup_stays_pending_until_real_relay(self) -> None:
        """明确收尾不跳过真实 Codex transcript，读后仍 read，正文后才 terminal。"""
        directory = self.task("explicit-read", "显式收尾但未转达", "进行中")
        self.orch_tab("explicit-read")
        self.wrapup_request("explicit-read")
        self.finish(directory, "显式收尾但未转达")
        self.main_rollup("--slug", "explicit-read")
        self.assertEqual(self.latest_version("explicit-read")["status"], "read")
        self.assertIn("w1:t1", self.herdr_state()["tabs"])
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：显式收尾但未转达 目标\n收尾完成"}})
        self.watch("--main", "--interval", "0.2", "--timeout", "1")
        self.assertEqual(self.latest_version("explicit-read")["status"], "terminal")
        self.assertNotIn("w1:t1", self.herdr_state()["tabs"])

    def test_real_cleanup_summary_replay_quiets_ads_cisp_and_keeps_medrec(self) -> None:
        """隔离回放真实 ads / cisp 清理证据，多轮 watch 不重复；medrec 无证据不终态。"""
        def replay(slug: str, title: str, prompt: str, count: int) -> None:
            directory = self.task(slug, title, "进行中")
            self.finish(directory, title)
            (directory / "wrapup.md").write_text(
                f"# 收尾汇总：{slug}\n\n## 清理\n- 已删 {count} 个 worktree、{count} 个本地任务分支。\n")
            (directory / "timeline.jsonl").write_text(json.dumps(
                {"at": time.time() - 5, "logged": time.time(), "event": "answered", "source": "prompt",
                 "head": prompt[:20]}) + "\n")
            self.main_rollup("--slug", slug)
            digest = self.version_digest(slug)
            (directory / "main-watch.json").write_text(json.dumps(
                {"rollup_emitted": digest, "rollup_emitted_at": time.time() - 900,
                 "relay_emitted": digest, "relay_emitted_at": time.time() - 900}))
            self.assertEqual(self.latest_version(slug)["status"], "terminal")
            for _ in range(3):
                _, events, _ = self.watch("--main", "--interval", "0.2", "--timeout", "1")
                self.assertFalse(any("rollup:完成" in event for event in events), events)
            state = json.loads((directory / "main-watch.json").read_text())
            self.assertEqual(state.get("terminal_digest"), digest)
            self.assertNotIn("rollup_emitted", state)
            self.assertNotIn("relay_emitted", state)
            self.assertEqual(json.loads((directory / "main-relay.json").read_text())["versions"][digest]["status"], "terminal")

        replay("ads-language-list", "排查录音语言缺失", "用户原话：排查录音语言缺失:收尾,已经发布到线上", 7)
        replay("cleanisp-evidence", "重做首页证据块", "用户原话：那收尾掉吧。请按收尾流程", 3)

        medrec = self.task("medrec-stem-params", "病历文书参数修复", "进行中")
        self.finish(medrec, "病历文书参数修复")
        self.orch_tab("medrec-stem-params")
        self.main_rollup("--slug", "medrec-stem-params")
        digest = self.version_digest("medrec-stem-params")
        (medrec / "main-watch.json").write_text(json.dumps(
            {"rollup_emitted": digest, "rollup_emitted_at": time.time() - 900,
             "relay_emitted": digest, "relay_emitted_at": time.time() - 900}))
        self.watch("--main", "--interval", "0.2", "--timeout", "1")
        state = json.loads((medrec / "main-watch.json").read_text())
        self.assertNotIn("terminal_digest", state)
        self.assertIn("rollup_emitted", state)
        self.assertEqual(self.latest_version("medrec-stem-params")["status"], "read")
        self.assertIn("w1:t1", self.herdr_state()["tabs"])
        self.assertFalse((medrec / "wrapup-tab-close.json").exists())

    def test_completed_rollup_without_wrapup_does_not_close_orch_tab(self) -> None:
        """完成和真实转达都成立，但没有用户收尾来源时不关编排者 tab。"""
        directory = self.task("done-only", "只完成", "进行中")
        self.orch_tab("done-only")
        self.finish(directory, "只完成")
        self.main_rollup("--slug", "done-only")
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：只完成 目标\n已完成"}})
        self.watch_events()
        self.assertEqual(self.latest_version("done-only")["status"], "relayed")
        self.assertIn("w1:t1", self.herdr_state()["tabs"])
        self.assertEqual([call for call in self.herdr_calls() if call[:2] == ["tab", "close"]], [])

    def test_wrapup_request_before_incomplete_summary_does_not_close(self) -> None:
        """收尾请求存在但最终 rollup 仍是收尾可以，不能把请求和普通完成混成已收尾。"""
        directory = self.task("wrapup-incomplete", "未完成收尾", "进行中")
        self.orch_tab("wrapup-incomplete")
        self.wrapup_request("wrapup-incomplete")
        self.finish(directory, "未完成收尾", "可以")
        self.main_rollup("--slug", "wrapup-incomplete")
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：未完成收尾 目标\n汇总完成，未清理"}})
        self.watch_events()
        self.assertEqual(self.latest_version("wrapup-incomplete")["status"], "relayed")
        self.assertIn("w1:t1", self.herdr_state()["tabs"])

    def test_explicit_wrapup_and_real_relay_close_only_current_orch_tab_once(self) -> None:
        """wrapup-sent + 已收尾完成 + 当前 transcript 真实转达时只关对应 orch tab，重复观察不再关。"""
        directory = self.task("wrapup-done", "显式收尾", "进行中")
        self.orch_tab("wrapup-done")
        self.wrapup_request("wrapup-done")
        self.finish(directory, "显式收尾")
        self.main_rollup("--slug", "wrapup-done")
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：显式收尾 目标\n收尾完成"}})
        self.watch_events()
        self.assertEqual(self.latest_version("wrapup-done")["status"], "terminal")
        state = self.herdr_state()
        self.assertNotIn("w1:t1", state["tabs"])
        self.assertIn("w1:main", state["tabs"])
        self.assertIn("w1:board", state["tabs"])
        calls = self.herdr_calls()
        self.assertEqual([call for call in calls if call[:2] == ["tab", "close"]], [["tab", "close", "w1:t1"]])
        self.watch_events()
        self.assertEqual([call for call in self.herdr_calls() if call[:2] == ["tab", "close"]],
                         [["tab", "close", "w1:t1"]])

    def test_board_wrapup_click_can_close_after_completed_relay(self) -> None:
        """看板 wrapup-clicked 也能作为显式收尾来源，但仍要求完成 rollup 和真实 relay。"""
        directory = self.task("wrapup-clicked", "看板收尾", "进行中")
        self.orch_tab("wrapup-clicked")
        self.wrapup_request("wrapup-clicked", "wrapup-clicked")
        self.finish(directory, "看板收尾")
        self.main_rollup("--slug", "wrapup-clicked")
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：看板收尾 目标\n收尾完成"}})
        self.watch_events()
        self.assertEqual(self.latest_version("wrapup-clicked")["status"], "terminal")
        self.assertNotIn("w1:t1", self.herdr_state()["tabs"])

    def test_claude_relay_keeps_existing_tab_lifecycle(self) -> None:
        """Claude transcript 真实转达仍走原有路径，不由 Codex 修复动作关闭 tab。"""
        directory = self.task("claude-main", "Claude 收尾", "进行中")
        self.orch_tab("claude-main")
        self.wrapup_request("claude-main")
        self.finish(directory, "Claude 收尾")
        state = self.herdr_state()
        state["panes"][self.pane].update({"agent": "claude", "session": "claude-s1"})
        self.set_herdr_state(state)
        self.transcript = self.home / ".claude" / "projects" / "w1" / "claude-s1.jsonl"
        self.transcript.parent.mkdir(parents=True)
        self.transcript.write_text("")
        self.main_rollup("--slug", "claude-main")
        self.append({"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn",
                       "content": [{"type": "text", "text": "【转达】目标：Claude 收尾 目标\n收尾完成"}]}})
        self.watch_events()
        self.assertEqual(self.latest_version("claude-main")["status"], "relayed")
        self.assertIn("w1:t1", self.herdr_state()["tabs"])
        self.assertEqual([call for call in self.herdr_calls() if call[:2] == ["tab", "close"]], [])

    def test_already_closed_or_missing_tab_is_safe(self) -> None:
        """tab 已经关闭或 orch.json 没有 tab_id 时，真实 relay 不报错也不碰主会话。"""
        directory = self.task("closed-tab", "已关闭 tab", "进行中")
        self.wrapup_request("closed-tab")
        self.finish(directory, "已关闭 tab")
        self.main_rollup("--slug", "closed-tab")
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：已关闭 tab 目标\n收尾完成"}})
        self.watch_events()
        self.assertTrue(directory.exists())
        self.assertIn(self.pane, self.herdr_state()["panes"])

        missing = self.task("missing-tab", "缺失 tab", "进行中")
        meta = json.loads((missing / "orch.json").read_text())
        meta.pop("tab_id")
        (missing / "orch.json").write_text(json.dumps(meta))
        self.wrapup_request("missing-tab")
        self.finish(missing, "缺失 tab")
        self.main_rollup("--slug", "missing-tab")
        self.append({"type": "event_msg", "payload": {"type": "task_complete",
                       "last_agent_message": "【转达】目标：缺失 tab 目标\n收尾完成"}})
        self.watch_events()
        self.assertIn(self.pane, self.herdr_state()["panes"])
