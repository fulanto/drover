"""桌面版 Herdr 的终端里各条命令怎么说。

命令行版 Herdr 给每个 pane 设 HERDR_ENV=1；桌面版 Herdr（herdr-core）不设，给每个终端设 HC_TERMINAL_ID。drover 只在命令行版
里能用：没有 HERDR_ENV=1、有 HC_TERMINAL_ID 就是桌面版的终端，原来说"不在 Herdr 里""认不出调用方""herdr 连不上"的几处改成
说明这是桌面版 Herdr 的终端、drover 要在命令行版 Herdr 里用、在这个终端里输入 herdr 进去、再 cd 到主工作台启动 claude / codex。
两个变量都有（在桌面版终端里进了命令行版）按命令行版算。

每一处都配一条普通终端（两个变量都没有）的对照：原来的话一字不变。main-register 和它的 --hook 在 test_main_register.py。
"""

from __future__ import annotations

import json
import unittest

from selftest_support import DroverTestCase

DESKTOP = {"HC_TERMINAL_ID": "t1"}
PHRASES = ("这是桌面版 Herdr 的终端", "命令行版 Herdr", "输入 herdr", "cd 到主工作台")
NO_CALLER = "认不出调用方的宿主（不在 Herdr 的 pane 里，或这个 pane 里没有 claude / codex agent）"
UNREACHABLE = "herdr 连不上（herdr agent list 失败）"
TASK = "### 背景\n测试用。\n\n### 要做的\n什么都不做。\n\n### 不做\n不改任何文件。\n"
BLOCK = "<!-- drover:routing:begin -->\n# drover 路由规则\n- 第一条\n<!-- drover:routing:end -->"


class DesktopTerminalTests(DroverTestCase):
    def both(self, *args: str) -> tuple:
        """同一条会报错的命令（退出码 1）在普通终端、桌面版终端里各跑一次，返回两边的 error。"""
        return tuple(self.drover_json(*args, rc=1, env=env)["error"] for env in ({}, DESKTOP))

    def assert_desktop(self, text: str, *absent: str) -> None:
        """text 是桌面版终端里的那句话：该说的都说了，absent（原来的话）一个都没有；整句在一行里。"""
        for phrase in PHRASES:
            self.assertIn(phrase, text)
        for phrase in absent:
            self.assertNotIn(phrase, text)
        self.assertNotIn("\n", text.rstrip("\n"))

    def test_preflight(self) -> None:
        """preflight：普通终端照旧说不在 Herdr 中；桌面版终端说明是桌面版的终端；HERDR_ENV=1 也在时按命令行版往下查"""
        plain, desktop = self.both("preflight")
        self.assertEqual(plain, "不在 Herdr 中（HERDR_ENV 不是 1），无法派发。请在 Herdr 管理的 pane 里运行。")
        self.assert_desktop(desktop, "不在 Herdr 中")
        inside = self.drover("preflight", rc=None, env={**DESKTOP, "HERDR_ENV": "1"})
        self.assertNotIn("桌面版", inside.stdout)

    def test_orch_start_and_agent_start(self) -> None:
        """orch-start、agent-start 认不出调用方的宿主：普通终端照旧让加 --kind；桌面版终端说明是桌面版的终端、不让加 --kind
        （加了也起不了 agent）；明确给了 --kind 的不拦"""
        request = self.tmp / "request.md"
        request.write_text("# 请求\n\n用户原话：测试\n")
        orch = ("orch-start", "--slug", "t1", "--name", "orch-t1", "--request-file", str(request), "--dry-run")
        plain, desktop = self.both(*orch)
        self.assertEqual(plain, f"{NO_CALLER}：加 --kind claude|codex 指定编排者跑在哪个宿主里")
        self.assert_desktop(desktop, "认不出调用方", "加 --kind")

        start = ("agent-start", "--name", "w2", "--slug", "s3", "--pane", "w1:p1", "--dry-run")
        plain, desktop = self.both(*start)
        self.assertEqual(plain, f"{self.state / 's3' / 'orch.json'} 里没有 default_kind，又{NO_CALLER}：加 --kind claude|codex")
        self.assert_desktop(desktop, "认不出调用方", "加 --kind")
        out = self.drover_json(*start, "--kind", "claude", env=DESKTOP)
        self.assertEqual((out["kind"], out["kind_source"]), ("claude", "explicit"))

    def test_brief(self) -> None:
        """brief 认不出该按哪个宿主写任务书：普通终端照旧让加 --kind；桌面版终端说明是桌面版的终端"""
        deps = self.tmp / "deps.json"
        deps.write_text(json.dumps({"worktree_path": str(self.work), "summary_for_prompt": "- 无", "items": []}))
        task = self.tmp / "task.md"
        task.write_text(TASK)
        plain, desktop = self.both("brief", "--slug", "s1", "--name", "w1", "--repo", str(self.work), "--wt", str(self.work),
                                   "--deps-json", str(deps), "--task-file", str(task), "--goal", "自测目标",
                                   "--evidence", "相关测试全过", "--dry-run")
        self.assertEqual(plain, f"herdr 里没有 agent w1，{self.state / 's1' / 'orch.json'} 里没有 default_kind，"
                                f"又{NO_CALLER}：加 --kind claude|codex（和要收任务书的 agent 一致）")
        self.assert_desktop(desktop, "认不出调用方", "加 --kind")

    def test_rollup_and_rules_note(self) -> None:
        """drover rollup、drover rules 开头那行"不是主会话（原因）"：普通终端照旧写不在 herdr 的 pane 里；桌面版终端写这是
        桌面版 Herdr 的终端（还是一行）；后面的内容照样输出"""
        (self.state / "t-a").mkdir()
        (self.state / "t-a" / "rollup.md").write_text("# t-a\n状态：等你决定\n## 需要你决定\n- 选 A 还是 B\n")
        (self.work / "AGENTS.md").write_text(BLOCK + "\n")
        for args, tail in ((("rollup", "--slug", "t-a"), "没记已读；下面是和主会话上次读的比"),
                           (("rules",), "没记成主会话已读；下面是和主会话载入时的比")):
            with self.subTest(command=args[0]):
                plain = self.drover(*args).stdout.splitlines()
                self.assertEqual(plain[0], f"# 不是主会话（不在 herdr 的 pane 里），{tail}")
                desktop = self.drover(*args, env=DESKTOP).stdout.splitlines()
                self.assertTrue(desktop[0].startswith("# 不是主会话（这是桌面版 Herdr 的终端"), desktop[0])
                self.assertTrue(desktop[0].endswith(f"），{tail}"), desktop[0])
                self.assert_desktop(desktop[0], "不在 herdr 的 pane 里")
                self.assertEqual(desktop[1:], plain[1:])

    def test_board_unreachable(self) -> None:
        """herdr 连不上（herdr agent list 失败）：drover board 的那一行、board --tab / --pane 的报错，普通终端照旧；桌面版终端
        说明是桌面版的终端（看板那一行开头的"drover 看板 · 时间 ·"照旧）"""
        state = self.herdr_state()
        state["fail"] = {"agent list": {"code": "server_not_running", "message": "fake herdr: no server"}}
        self.set_herdr_state(state)
        head = r"^drover 看板 · \d\d-\d\d \d\d:\d\d · "
        plain = self.drover("board", rc=1).stdout
        self.assertRegex(plain, head + r"herdr 连不上（herdr agent list 失败）\n$")
        desktop = self.drover("board", rc=1, env=DESKTOP).stdout
        self.assertRegex(desktop, head + "这是桌面版 Herdr 的终端")
        self.assert_desktop(desktop, "herdr 连不上")
        for flag in ("--tab", "--pane"):
            with self.subTest(flag=flag):
                plain, desktop = self.both("board", flag)
                self.assertEqual(plain, UNREACHABLE)
                self.assert_desktop(desktop, "herdr 连不上")


if __name__ == "__main__":
    unittest.main(verbosity=2)
