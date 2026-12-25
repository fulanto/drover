"""编排者（orchestrator）相关：orch-start 的开场提示和入口检查、slug 保留名、orch-status、worker 会话名、旧名字残留；
宿主（--kind）不给时跟主会话走：orch-start 跟调用方、记 default_kind，agent-start 先用 default_kind 再用调用方。

drover 全面改过一次名：入口都叫 drover（/drover 命令、$drover 技能、~/.drover/bin/drover），
中间层叫编排者（orch），派发这个动作的名字（flow/dispatch.md、<slug>/dispatch.md、=== DISPATCH RESULT ===）不变；不留旧名字的兼容。
旧名字的正则用 [x] 字符类写：本文件自己也不出现旧名字的字面串，`git grep` 查残留时不会被它干扰。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import time
import unittest
from pathlib import Path
from typing import Optional

from selftest_screens import CODEX_QUOTE_WORKING, IDLE_AFTER_START, QUOTE_NAMED, SUBAGENT_DIALOG
from selftest_support import DROVER, ORCH_WINDOW_ARGS, PKG, DroverTestCase, no_main_rules_args, rollup_digest

FLOW = PKG / "flow"
# 写完 rollup 还挂着 Monitor 的编排者（herdr 报 done，屏幕修正成 waiting-background(1)）
MONITOR = """⏺ 两个 worker 都在干活，等 monitor 的事件。

✻ Baked for 11m 22s · done 12:44 AM · 1 monitor still running
────────────────
❯
────────────────
  ⏵⏵ accept edits on · 1 monitor · ← 1 agent"""

# 开场提示和 CLI 里都不能再出现的旧名字（旧 CLI、旧状态目录、旧命令 / 技能入口、旧角色名）。
OLD_NAME_RE = re.compile(r"c[o]ord|协[调]者|Orchestr[a]tor|\$d[i]spatch|d[i]spatch 技能|Skill 工具调用 d[i]spatch"
                         r"|\.herdr/d[i]spatch|bin/d[i]spatch|skills/d[i]spatch|commands/d[i]spatch|Skill\(d[i]spatch\)"
                         r"|D[i]spatchError|D[I]SPATCH_HOME|D[I]SPATCH_BIN")
# 改名时特意不改的：派发这个动作的名字（flow/dispatch.md、<slug>/dispatch.md、=== DISPATCH RESULT ===）。bin/drover 里的 dispatch 只能是这些。
KEEP_DISPATCH_RE = re.compile(r"dispatch\.md|DISPATCH_DOC|=== DISPATCH RESULT ===|# dispatch: ")
RESERVED = ("pkg", "src", "bin", "backups", "baselines", "locks", "oncall-images")


def set_caller(case: DroverTestCase, agent: Optional[str], pane: str = "w0:p1") -> None:
    """调用方（跑 drover 的那个 pane）：HERDR_PANE_ID 设成 pane，假 herdr 在这个 pane 里放一个类型为 agent 的会话；
    agent 为 None 时 pane 里没有 agent（herdr agent get 报 agent_not_found）。"""
    case.env["HERDR_PANE_ID"] = pane
    state = case.herdr_state()
    state["panes"] = {pane: {"agent": agent} if agent else {"present": False}}
    case.set_herdr_state(state)


def kinds(out: dict) -> tuple:
    return out["kind"], out["kind_source"], out["default_kind"]


class OrchStartTests(DroverTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.request = self.tmp / "request.md"
        self.request.write_text("# 请求\n\n用户原话：测试\n")
        self.claude_command = self.home / ".claude" / "commands" / "drover.md"
        self.codex_skill = self.home / ".codex" / "skills" / "drover" / "SKILL.md"

    def install_entries(self, claude: bool = True, codex: bool = True) -> None:
        """在临时 HOME 里放 install.py 装的两个入口（内容随便，orch-start 只看文件在不在）。"""
        for path, wanted in ((self.claude_command, claude), (self.codex_skill, codex)):
            if wanted:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("---\nname: drover\n---\n")

    def orch_start(self, slug: str, *extra: str, rc: int = 0) -> dict:
        return self.drover_json("orch-start", "--slug", slug, "--name", f"orch-{slug}"[:32],
                                "--request-file", str(self.request), "--dry-run", *extra, rc=rc)

    def assert_no_old_names(self, out: dict) -> None:
        text = out["kickoff"] + "\n" + "\n".join(out["planned"])
        self.assertIsNone(OLD_NAME_RE.search(text), OLD_NAME_RE.findall(text))

    def test_claude_kickoff_new_names(self) -> None:
        """claude 编排者：编排者称呼、Skill 工具调用 drover、--orch <slug>、编排者模式；会话名 orch-<slug>；workspace label orch"""
        self.install_entries(codex=False)
        out = self.orch_start("t1", "--kind", "claude", "--args", "@shop --review")
        kickoff = out["kickoff"]
        self.assertTrue(kickoff.startswith("你是任务 t1 的「编排者」（orchestrator）"), kickoff)
        self.assertIn("然后用 Skill 工具调用 drover，参数是：--orch t1 @shop --review", kickoff)
        self.assertIn("接手之前的编排者：先读 ~/.drover/t1/dispatch.md 和 rollup.md", kickoff)
        self.assertIn("按 dispatch.md 的「编排者模式」一节运行", kickoff)
        self.assertIn("不要用向用户提问的工具（AskUserQuestion）", kickoff)
        self.assertIn(str(self.state / "t1" / "rollup.md"), kickoff)
        self.assertEqual(out["planned"][0], f"herdr workspace create --cwd {self.work} --label orch --no-focus")
        self.assertIn(f"--name orch-t1 --add-dir {self.state}", out["planned"][2])
        self.assert_no_old_names(out)
        self.assertFalse((self.state / "t1").exists())  # dry-run 不建任务目录

    def test_codex_kickoff_new_names(self) -> None:
        """codex 编排者：$drover 技能和它的 SKILL.md 路径、流程文档路径、追踪用 ~/.drover/bin/drover watch"""
        self.install_entries(claude=False)
        out = self.orch_start("t2", "--kind", "codex")
        kickoff = out["kickoff"]
        self.assertIn(f"然后使用 drover 技能（$drover，文件 {self.codex_skill}），它会让你完整读 "
                      f"{DROVER.parent.parent / 'flow' / 'dispatch.md'} 并照做；流程里的 $ARGUMENTS 就是：--orch t2", kickoff)
        self.assertIn("「编排者」", kickoff)
        self.assertIn("「编排者模式」", kickoff)
        self.assertIn("`~/.drover/bin/drover watch --until-event --timeout 1500 <agent名>...`", kickoff)
        self.assertIn("request_user_input / request_user_input_async", kickoff)
        self.assertIn("-s danger-full-access", out["planned"][2])
        self.assert_no_old_names(out)

    def test_kickoff_rereads_files_after_compaction(self) -> None:
        """上下文快满时原地压缩接着做（用户定的）：编排者、子编排者，claude、codex 的开场 prompt 都写被自动压缩后先重读
        流程文档（主干，加上目录里正在走的那一步的那份）、request.md、状态文件和 rollup.md（技能正文压缩后只带回前 5,000
        token，dispatch.md 里那条规则带不回来）；两种宿主这一句逐字相同。codex 另有一句：附录 B 在技能文件里，压缩后也重读"""
        self.install_entries()
        (self.state / "t5").mkdir()
        (self.state / "t5" / "dispatch.md").write_text("# dispatch: t5\n")
        step = "加上它开头目录里你正在走的那一步的那份"
        sentences = {}
        for kind in ("claude", "codex"):
            for slug, extra, docs in (("t4", (), f"流程文档 {FLOW / 'dispatch.md'}（主干，{step}）"),
                                      ("t5-shop", ("--parent", "t5"),
                                       f"流程文档 {FLOW / 'dispatch.md'}（主干，{step}）和 {FLOW / 'sub-orch.md'}")):
                with self.subTest(kind=kind, slug=slug):
                    kickoff = self.orch_start(slug, "--kind", kind, *extra)["kickoff"]
                    want = (f"上下文快满了不用停下：被自动压缩后（对话开头变成一段摘要），先重读{docs}、{self.request}、"
                            f"状态文件 ~/.drover/{slug}/dispatch.md 和 {self.state / slug / 'rollup.md'}，再接着做")
                    self.assertIn(want, kickoff)
                    self.assertNotIn("80%", kickoff)
                    self.assertEqual(f"{self.codex_skill} 里的「附录 B：Codex」（被自动压缩后也重读它）" in kickoff, kind == "codex")
                    sentences[kind, slug] = next(line for line in kickoff.splitlines() if "上下文快满了" in line)
        for slug in ("t4", "t5-shop"):
            self.assertEqual(sentences["claude", slug], sentences["codex", slug], slug)

    # ---- claude 编排者不加载主会话的规则（主工作台的 CLAUDE.md / AGENTS.md）

    def orch_pair(self, kind: str) -> list:
        """顶层编排者 t3 和它的子编排者 t3-shop 各 --dry-run 一次：[(交给宿主的参数, 开场 prompt)]。"""
        self.install_entries()
        (self.state / "t3").mkdir(exist_ok=True)
        (self.state / "t3" / "dispatch.md").write_text("# dispatch: t3\n")
        outs = [self.orch_start("t3", "--kind", kind), self.orch_start("t3-shop", "--kind", kind, "--parent", "t3")]
        return [(shlex.split(next(p for p in out["planned"] if p.startswith("herdr agent start")).split(" -- ", 1)[1]),
                 out["kickoff"]) for out in outs]

    def set_workspace(self, path: Path) -> None:
        (self.state / "config.json").write_text(json.dumps({"workspace": str(path), "repo_dirs": [str(path)]}))

    def test_claude_orch_does_not_load_main_rules(self) -> None:
        """claude 编排者、子编排者的启动参数带 --settings，按主工作台的绝对路径排除 CLAUDE.md 和 AGENTS.md；主工作台经软链、
        路径带单引号（herdr 的续命令不收单引号）时也排得掉、续命令也合格。codex 的参数里没有"""
        for args, _ in self.orch_pair("claude"):
            self.assertEqual(args[-2:], no_main_rules_args(self.work))
        for args, _ in self.orch_pair("codex"):
            self.assertNotIn("--settings", args)
            self.assertNotIn("claudeMdExcludes", " ".join(args))
        link = self.tmp / "link"
        link.symlink_to(self.work)
        self.set_workspace(link)
        for args, _ in self.orch_pair("claude"):
            self.assertEqual(args[-2:], no_main_rules_args(link, self.work))
        quoted = self.tmp / "it's"
        quoted.mkdir()
        self.set_workspace(quoted)
        for args, _ in self.orch_pair("claude"):
            self.assertNotIn("'", args[-1])
            self.assertEqual(json.loads(args[-1]), json.loads(no_main_rules_args(quoted)[1]))

    def test_autocompact_window_only_for_claude_orch(self) -> None:
        """claude 编排者、子编排者的启动参数里有 --autocompact 600000（自动压缩窗口只给编排者调大）；codex 编排者、
        claude worker 都没有"""
        for args, _ in self.orch_pair("claude"):
            at = args.index("--autocompact")
            self.assertEqual((args[at:at + 2], args.count("--autocompact")), (ORCH_WINDOW_ARGS, 1))
        others = [args for args, _ in self.orch_pair("codex")]
        worker = self.drover_json("agent-start", "--name", "w1", "--kind", "claude", "--slug", "t3", "--pane", "w1:p1",
                                  "--dry-run")
        others.append(shlex.split(worker["planned"][0]))
        for args in others:
            self.assertNotIn("--autocompact", args)

    def test_claude_kickoff_points_at_users_own_rules(self) -> None:
        """整份不加载，区块外用户自己写的也没了：claude 编排者、子编排者的开场给出文件和行号（区块前后各一段；CLAUDE.md 里
        @AGENTS.md 之外的；没有区块、标记不成对的整份算），并说清只读这几行（只写"先读第几行"时，真实 claude 会把整份读进来，
        等于没排除）；只有区块和 @AGENTS.md 时不提"""
        begin, end = "<!-- drover:routing:begin -->", "<!-- drover:routing:end -->"
        block = f"{begin}\n主会话的规则\n\n{end}\n"
        agents, claude = self.work / "AGENTS.md", self.work / "CLAUDE.md"
        cases = {
            "两份都没有": (None, None, []),
            "只有区块": (block, "@AGENTS.md\n", []),
            "区块前后都有": (f"# 工作台\n\n仓库在下面\n\n{block}\n## 我的补充\n\n- 一\n- 二\n", "@AGENTS.md\n",
                       [f"{agents} 第 1–3、10–13 行"]),
            "CLAUDE.md 也有": (f"{block}\n- 一行\n", "@AGENTS.md\n\n用中文回答\n",
                             [f"{agents} 第 6 行", f"{claude} 第 3 行"]),
            "没有区块": ("# 工作台\n\n- 一\n", None, [f"{agents} 第 1–3 行"]),
            "标记不成对": (f"{begin}\n主会话的规则\n", "@AGENTS.md\n", [f"{agents} 第 1–2 行"]),
        }
        for name, (agents_text, claude_text, want) in cases.items():
            with self.subTest(name):
                for path, text in ((agents, agents_text), (claude, claude_text)):
                    path.unlink(missing_ok=True)
                    if text is not None:
                        path.write_text(text)
                for _, kickoff in self.orch_pair("claude"):
                    last = kickoff.splitlines()[-1]
                    self.assertTrue(last.startswith("主会话的路由规则没给你加载"), last)
                    self.assertNotIn("你忽略它", kickoff)
                    if want:
                        self.assertIn("只读这几行（Read 带 offset 和 limit）", last)
                        self.assertTrue(last.endswith(f"不要读：{'；'.join(want)}。"), last)
                    else:
                        self.assertNotIn("先读", last)
        # CLAUDE.md 是 AGENTS.md 的软链：同一份内容只说一次
        claude.unlink()
        claude.symlink_to(agents)
        agents.write_text(f"{block}\n- 一行\n")
        for _, kickoff in self.orch_pair("claude"):
            self.assertTrue(kickoff.splitlines()[-1].endswith(f"不要读：{agents} 第 6 行。"), kickoff)

    def test_codex_kickoff_still_says_ignore(self) -> None:
        """codex 照旧自动加载 AGENTS.md（没有排除它的设置）：开场最后一句还是让它忽略，区块外有没有补充都不变"""
        (self.work / "AGENTS.md").write_text("# 工作台\n\n- 我的补充\n")
        for _, kickoff in self.orch_pair("codex"):
            self.assertEqual(kickoff.splitlines()[-1],
                             f"{self.work / 'AGENTS.md'}（CLAUDE.md 引用的就是它）的路由规则是给主会话用的，你忽略它。")

    def test_sub_orch_kickoff_trial_first(self) -> None:
        """子编排者的开场和 flow/sub-orch.md 说法一致：条目验收通过后先做试集成，再写「等上层转达提交推送」停下"""
        for kind in ("claude", "codex"):
            (_, top), (_, sub) = self.orch_pair(kind)
            self.assertIn("条目验收通过后先读 ~/.drover/pkg/flow/integrate.md 做「试集成」（不提交、不推），"
                          "再在 rollup 写「等上层转达提交推送」并停下", sub)
            self.assertNotIn("试集成", top)

    def test_sub_orch_kickoff_new_names(self) -> None:
        """子编排者（claude、codex 都试）：子编排者 / 上层编排者、--orch <slug> --parent <上层>、拆出去的 flow/sub-orch.md"""
        self.install_entries()
        (self.state / "t3").mkdir()
        (self.state / "t3" / "dispatch.md").write_text("# dispatch: t3\n")
        for kind in ("claude", "codex"):
            with self.subTest(kind):
                out = self.orch_start("t3-shop", "--kind", kind, "--parent", "t3")
                kickoff = out["kickoff"]
                self.assertTrue(kickoff.startswith("你是任务 t3-shop 的「子编排者」，由上层编排者（任务 t3，"
                                                   "状态文件 ~/.drover/t3/dispatch.md）派来"), kickoff)
                self.assertIn("--orch t3-shop --parent t3", kickoff)
                self.assertIn("接手之前的子编排者", kickoff)
                self.assertIn("先读 ~/.drover/pkg/flow/sub-orch.md", kickoff)
                self.assertIn("等上层编排者转达答复", kickoff)
                self.assertIn("Skill 工具调用 drover" if kind == "claude" else "$drover", kickoff)
                self.assert_no_old_names(out)

    def test_claude_requires_drover_command(self) -> None:
        """claude 编排者要 ~/.claude/commands/drover.md：没有（或是断掉的软链）就报错让先跑 install.py --host claude，不调 herdr"""
        self.install_entries(claude=False)
        self.claude_command.parent.mkdir(parents=True)
        for state in ("missing", "dangling"):
            with self.subTest(state):
                if state == "dangling":
                    self.claude_command.symlink_to(self.tmp / "gone" / "drover.md")
                out = self.orch_start("t4", "--kind", "claude", rc=1)
                self.assertIn(str(self.claude_command), out["error"])
                self.assertIn("/drover 命令", out["error"])
                self.assertIn("先跑 python3 ~/.drover/pkg/install.py --host claude", out["error"])
        self.assertEqual(self.herdr_calls(), [])
        self.assertFalse((self.state / "t4").exists())

    def test_codex_requires_drover_skill(self) -> None:
        """codex 编排者要 ~/.codex/skills/drover/SKILL.md：没有就报错让先跑 install.py --host codex"""
        self.install_entries(codex=False)
        out = self.orch_start("t5", "--kind", "codex", rc=1)
        self.assertIn(str(self.codex_skill), out["error"])
        self.assertIn("drover 技能", out["error"])
        self.assertIn("先跑 python3 ~/.drover/pkg/install.py --host codex", out["error"])
        self.assertEqual(self.herdr_calls(), [])

    def test_reuses_orch_workspace(self) -> None:
        """已有 label 为 orch 的 workspace 就在里面新开 tab；别的 label（比如 drover）不算"""
        d = self.load_drover()
        for workspaces, want in (([{"label": "drover", "workspace_id": "w1"}, {"label": "orch", "workspace_id": "w9"}],
                                  ("w9", None, [])),
                                 ([{"label": "drover", "workspace_id": "w1"}],
                                  (None, None, [f"herdr workspace create --cwd {self.work} --label orch --no-focus"]))):
            d.herdr = lambda args, timeout=None, ws=workspaces: (True, {"workspaces": ws})
            self.assertEqual(d.orch_workspace(True), want)

    def test_writes_orch_json(self) -> None:
        """真起编排者（herdr、启动、发 prompt 都换成假的）：任务目录里写 orch.json；子编排者再往上层状态文件追加一行"""
        self.install_entries()
        d = self.load_drover()
        d.herdr = lambda args, timeout=None: (
            (True, {"workspaces": [{"label": "orch", "workspace_id": "w9"}]}) if args[:2] == ["workspace", "list"] else
            (True, {"root_pane": {"pane_id": "w9:p2"}, "tab": {"tab_id": "w9:t2"}}) if args[:2] == ["tab", "create"] else
            (False, {"code": "unexpected", "message": " ".join(args)}))
        started = []
        d.start_agent = lambda name, kind, pane, agent_args, dry_run: started.append((name, pane, agent_args)) or {"ok": True}
        d.send_prompt = lambda name, text, timeout_ms: {"ok": True, "outcome": "settled"}
        (self.state / "t6").mkdir()
        (self.state / "t6" / "dispatch.md").write_text("# dispatch: t6\n")
        for slug, parent in (("t6", None), ("t6-shop", "t6")):
            res = d.cmd_orch_start(argparse.Namespace(slug=slug, name=f"orch-{slug}", kind="claude", request_file=str(self.request),
                                                      args=None, effort=None, model=None, parent=parent, dry_run=False))
            self.assertTrue(res["ok"], res)
            meta = json.loads((self.state / slug / "orch.json").read_text())
            self.assertEqual((meta["slug"], meta["name"], meta["kind"], meta["default_kind"], meta["parent"],
                              meta["tab_id"], meta["pane_id"]),
                             (slug, f"orch-{slug}", "claude", "claude", parent, "w9:t2", "w9:p2"))
            self.assertEqual(sorted(p.name for p in (self.state / slug).glob("*.json")),
                             ["orch.json", "parent.json"] if parent else ["orch.json"])
        self.assertIn("--name", started[0][2])
        self.assertEqual(started[0][2][started[0][2].index("--name") + 1], "orch-t6")
        self.assertIn("子编排者 orch-t6-shop（任务 t6-shop，tab w9:t2，pane w9:p2）",
                      (self.state / "t6" / "dispatch.md").read_text())

    # ---- 宿主：不给 --kind 时跟主会话走（主会话是 Codex 时，派出的编排者和 worker 仍是 Claude Code）

    def test_orch_start_reports_resume_command(self) -> None:
        """orch-start 起好就把续命令报给 herdr（编排者的启动参数 + --resume <herdr 报的会话 ID>，herdr 重启后按它拉回），
        记进 orch.json 的 resume_reported_session；codex 编排者第一轮之前 herdr 没有会话 ID：不报、返回里写原因（后台维护补报），
        orch.json 里是 null。子编排者走同一条路"""
        self.install_entries()
        state = self.herdr_state()
        state["workspaces"] = [{"label": "orch", "workspace_id": "w9"}]
        state["starting"] = {"orch-t1": {"status": "idle", "agent": "claude", "screen": IDLE_AFTER_START},
                             "orch-t2": {"status": "idle", "agent": "codex", "screen": "› Ask Codex to do anything"}}
        self.set_herdr_state(state)

        def orch_start(slug: str, kind: str) -> dict:
            p = self.drover_in_process("orch-start", "--slug", slug, "--name", f"orch-{slug}", "--kind", kind,
                                       "--request-file", str(self.request))
            return json.loads(p.stdout)

        out = orch_start("t1", "claude")
        agents = self.herdr_state()["agents"]
        want = ["claude", *agents["orch-t1"]["args"], "--resume", "fake-session-orch-t1"]
        self.assertIn(f"--add-dir {self.state}", " ".join(want))
        self.assertEqual(out["herdr_resume"], {"reported": True, "session_id": "fake-session-orch-t1", "argv": want})
        self.assertEqual(agents["orch-t1"]["resume_argv"], want)
        meta = json.loads((self.state / "t1" / "orch.json").read_text())
        self.assertEqual((meta["name"], meta["resume_reported_session"]), ("orch-t1", "fake-session-orch-t1"))
        out = orch_start("t2", "codex")
        self.assertEqual((out["ok"], out["herdr_resume"]["reported"]), (True, False))
        self.assertIn("会话 ID", out["herdr_resume"]["reason"])
        self.assertIsNone(json.loads((self.state / "t2" / "orch.json").read_text())["resume_reported_session"])
        self.assertEqual([r["pane"] for r in self.herdr_state()["resume_reports"]], [agents["orch-t1"]["pane_id"]])

    def test_kind_follows_caller(self) -> None:
        """不给 --kind：编排者跟调用方（主会话，HERDR_PANE_ID 那个 pane）里的 agent 走，claude、codex 各一次；
        default_kind（任务里 worker 的默认宿主）也是它，kind_source 是 caller"""
        self.install_entries()
        for kind in ("claude", "codex"):
            with self.subTest(kind):
                set_caller(self, kind)
                out = self.orch_start("t1")
                self.assertEqual(kinds(out), (kind, "caller", kind))
                self.assertIn(f"herdr agent start orch-t1 --kind {kind} --pane", out["planned"][2])
                self.assertIn("Skill 工具调用 drover" if kind == "claude" else "$drover", out["kickoff"])
        self.assertIn(["agent", "get", "w0:p1"], self.herdr_calls())

    def test_explicit_kind_keeps_caller_default(self) -> None:
        """显式 --kind 只管编排者：主会话是 claude、--kind codex → 编排者 codex（explicit），worker 默认仍是主会话的 claude"""
        self.install_entries()
        set_caller(self, "claude")
        out = self.orch_start("t2", "--kind", "codex")
        self.assertEqual(kinds(out), ("codex", "explicit", "claude"))
        self.assertIn("-s danger-full-access", out["planned"][2])

    def test_sub_orch_inherits_default_kind(self) -> None:
        """子编排者：default_kind 取上层 orch.json 的（主会话的宿主），不取调用方（上层编排者）；上层 orch.json 没有这个字段
        （旧版起的）时用调用方；编排者本身不给 --kind 时跟调用方，给了照用"""
        self.install_entries()
        (self.state / "t3").mkdir()
        (self.state / "t3" / "dispatch.md").write_text("# dispatch: t3\n")
        parent_meta = self.state / "t3" / "orch.json"
        set_caller(self, "claude")  # 主会话是 codex，用户写了 --orch claude：上层编排者跑在 claude 里
        for meta, want in (({"slug": "t3", "kind": "claude", "default_kind": "codex"}, ("claude", "caller", "codex")),
                           ({"slug": "t3", "kind": "claude"}, ("claude", "caller", "claude"))):
            with self.subTest(meta):
                parent_meta.write_text(json.dumps(meta))
                self.assertEqual(kinds(self.orch_start("t3-shop", "--parent", "t3")), want)
        parent_meta.write_text(json.dumps({"slug": "t3", "kind": "claude", "default_kind": "codex"}))
        out = self.orch_start("t3-shop", "--parent", "t3", "--kind", "codex")
        self.assertEqual(kinds(out), ("codex", "explicit", "codex"))

    def test_unknown_caller_needs_kind(self) -> None:
        """认不出调用方（不在 herdr pane 里、pane 里没有 agent、agent 不是 claude / codex）又没给 --kind → 报错让加 --kind，
        不悄悄回落成 claude；给了 --kind 照常，default_kind 取 --kind"""
        self.install_entries()
        for case in ("no_pane", "no_agent", "other_agent"):
            with self.subTest(case):
                if case != "no_pane":
                    set_caller(self, None if case == "no_agent" else "opencode")
                out = self.orch_start("t4", rc=1)
                self.assertIn("认不出调用方的宿主", out["error"])
                self.assertIn("加 --kind claude|codex", out["error"])
                self.assertEqual(kinds(self.orch_start("t4", "--kind", "codex")), ("codex", "explicit", "codex"))
        self.assertFalse((self.state / "t4").exists())

    def test_orch_json_records_default_kind(self) -> None:
        """真起（herdr、启动、发 prompt 换成假的）：主会话 codex 不给 --kind 起顶层编排者 → orch.json 的 kind、default_kind
        都是 codex；上层编排者（claude）不给 --kind 起子编排者 → kind claude，default_kind 仍是 codex（取上层 orch.json）"""
        self.install_entries()
        d = self.load_drover()
        hosts = {"w0:p1": "codex", "w9:p2": "claude"}  # 主会话、上层编排者所在的 pane
        d.herdr = lambda args, timeout=None: (
            (True, {"workspaces": [{"label": "orch", "workspace_id": "w9"}]}) if args[:2] == ["workspace", "list"] else
            (True, {"root_pane": {"pane_id": "w9:p2"}, "tab": {"tab_id": "w9:t2"}}) if args[:2] == ["tab", "create"] else
            (True, {"agent": {"agent": hosts[args[2]]}}) if args[:2] == ["agent", "get"] else
            (False, {"code": "unexpected", "message": " ".join(args)}))
        started = []
        d.start_agent = lambda name, kind, pane, agent_args, dry_run: started.append(kind) or {"ok": True}
        d.send_prompt = lambda name, text, timeout_ms: {"ok": True, "outcome": "settled"}
        (self.state / "t7").mkdir()
        (self.state / "t7" / "dispatch.md").write_text("# dispatch: t7\n")
        for slug, parent, caller, want in (("t7", None, "w0:p1", ("codex", "codex")),
                                           ("t7-shop", "t7", "w9:p2", ("claude", "codex"))):
            os.environ["HERDR_PANE_ID"] = caller
            res = d.cmd_orch_start(argparse.Namespace(slug=slug, name=f"orch-{slug}", kind=None, request_file=str(self.request),
                                                      args=None, effort=None, model=None, parent=parent, dry_run=False))
            self.assertTrue(res["ok"], res)
            self.assertEqual(kinds(res), (want[0], "caller", want[1]))
            meta = json.loads((self.state / slug / "orch.json").read_text())
            self.assertEqual((meta["kind"], meta["default_kind"]), want)
        self.assertEqual(started, ["codex", "claude"])


class OrchResumeTests(DroverTestCase):
    """续做旧任务（--args "resume <slug>"，这个 slug 已有 orch.json）：--request-file 可省，用任务目录里原来的 request.md；
    --kind 不给时沿用原任务的宿主（kind_source resume），default_kind 也沿用原任务的，主会话换了宿主也一样；给了 --kind 照用户的。
    新任务（不是 resume，或者 resume 的 slug 没有 orch.json）照旧必填 --request-file，报错和以前一样。
    以前（12-19、12-20 Codex 主会话实测）照规则只写 --args "resume <slug>" 就报 required: --request-file，只好另起 slug。"""

    def setUp(self) -> None:
        super().setUp()
        for path in (self.home / ".claude" / "commands" / "drover.md",
                     self.home / ".codex" / "skills" / "drover" / "SKILL.md"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("---\nname: drover\n---\n")

    def old_task(self, slug: str, request: Optional[str] = "# 请求\n\n## 目标\n原来的目标\n", **meta) -> Path:
        """原来的任务：~/.drover/<slug>/orch.json（内容 meta）和 request.md（request 是 None 时没有这个文件）。"""
        d = self.state / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "orch.json").write_text(json.dumps({"slug": slug, "name": f"orch-{slug}", "parent": None, **meta}))
        if request is not None:
            (d / "request.md").write_text(request)
        return d

    def resume(self, slug: str, *extra: str, rc: int = 0) -> dict:
        """主会话照规则续做：orch-start --args "resume <slug>"，不带 --request-file、--kind（--dry-run）。"""
        return self.drover_json("orch-start", "--slug", slug, "--name", f"orch-{slug}-2", "--args", f"resume {slug}",
                                "--dry-run", *extra, rc=rc)

    @staticmethod
    def launch_plan(out: dict) -> str:
        return next(p for p in out["planned"] if p.startswith("herdr agent start"))

    def test_resume_keeps_request_and_host(self) -> None:
        """Claude 任务、Codex 任务各一个，主会话换成另一种宿主以后续做：不带 --request-file / --kind 照样起，开场 prompt 读
        原来的 request.md；编排者和 default_kind 都沿用原任务的（kind_source resume），不跟主会话走"""
        for kind, caller in (("claude", "codex"), ("codex", "claude")):
            with self.subTest(kind):
                slug = f"t-{kind}"
                d = self.old_task(slug, kind=kind, default_kind=kind)
                set_caller(self, caller)
                out = self.resume(slug)
                self.assertEqual(kinds(out), (kind, "resume", kind))
                self.assertIn(f"1. 先读 {d / 'request.md'}：", out["kickoff"])
                self.assertIn(f"--orch {slug} resume {slug}", out["kickoff"])
                self.assertIn(f"herdr agent start orch-{slug}-2 --kind {kind} --pane", self.launch_plan(out))

    def test_resume_explicit_kind_wins(self) -> None:
        """续做时给了 --kind（用户点名换宿主）：编排者照用户的（explicit）；default_kind 仍是原任务的（--kind 只管编排者）"""
        self.old_task("t1", kind="claude", default_kind="claude")
        set_caller(self, "codex")
        out = self.resume("t1", "--kind", "codex")
        self.assertEqual(kinds(out), ("codex", "explicit", "claude"))
        self.assertIn("-s danger-full-access", self.launch_plan(out))

    def test_resume_old_record_without_default_kind(self) -> None:
        """原 orch.json 是这个字段之前写的（没有 default_kind）：编排者照样沿用原来的 kind，default_kind 退回现在的做法（调用方）"""
        self.old_task("t1", kind="claude")
        set_caller(self, "codex")
        self.assertEqual(kinds(self.resume("t1")), ("claude", "resume", "codex"))

    def test_resume_given_request_file_used(self) -> None:
        """续做时给了 --request-file 就用给的那份"""
        d = self.old_task("t1", kind="claude", default_kind="claude")
        other = self.tmp / "other-request.md"
        other.write_text("# 请求\n\n补充的上下文\n")
        out = self.resume("t1", "--request-file", str(other))
        self.assertIn(f"1. 先读 {other}：", out["kickoff"])
        self.assertNotIn(str(d / "request.md"), out["kickoff"])

    def test_new_task_still_needs_request_file(self) -> None:
        """新任务（不是 resume）：照旧必填 --request-file，报错文字和以前一样（argparse 的），不建目录、不调 herdr。
        resume 但这个 slug 没有 orch.json（slug 写错了，或者其实是新任务；任务目录里有 request.md 也一样）：同样要 --request-file，
        报错写明没有这个任务的记录"""
        for args in (("--slug", "t1", "--name", "orch-t1"), ("--slug", "t1", "--name", "orch-t1", "--args", "@shop")):
            with self.subTest(args):
                p = self.drover("orch-start", *args, "--kind", "claude", "--dry-run", rc=2)
                self.assertIn("error: the following arguments are required: --request-file", p.stderr)
        (self.state / "t2").mkdir()
        (self.state / "t2" / "request.md").write_text("# 请求\n")
        out = self.resume("t2", "--kind", "claude", rc=1)
        self.assertIn(f"没有记录（{self.state / 't2' / 'orch.json'}）", out["error"])
        self.assertIn("传 --request-file", out["error"])
        self.assertEqual(self.herdr_calls(), [])
        self.assertFalse((self.state / "t1").exists())
        self.assertEqual(sorted(p.name for p in (self.state / "t2").iterdir()), ["request.md"])

    def test_resume_without_request_md_errors(self) -> None:
        """续做的任务目录里没有 request.md、或是空的：报错写明原来那份的路径、要传 --request-file，不调 herdr"""
        d = self.old_task("t1", request=None, kind="claude", default_kind="claude")
        for content in (None, " \n"):
            with self.subTest(content):
                if content is not None:
                    (d / "request.md").write_text(content)
                out = self.resume("t1", rc=1)
                self.assertIn(str(d / "request.md"), out["error"])
                self.assertIn("传 --request-file", out["error"])
        self.assertEqual(self.herdr_calls(), [])


class ReservedSlugTests(DroverTestCase):
    def test_reserved_slugs_rejected(self) -> None:
        """slug 不能是 ~/.drover 下的固定目录名（pkg、src、bin、backups、baselines、locks、oncall-images）：orch-start、agent-start、brief、
        integrate、review、collect 都拒绝，不建目录、不调 herdr；只是包含这些词的 slug（pkg-x）照常"""
        command = self.home / ".claude" / "commands" / "drover.md"
        command.parent.mkdir(parents=True)
        command.write_text("# drover\n")
        request = self.tmp / "request.md"
        request.write_text("# 请求\n")
        for slug in RESERVED:
            with self.subTest(slug):
                out = self.drover_json("orch-start", "--slug", slug, "--name", "orch-x", "--request-file", str(request),
                                       "--dry-run", rc=1)
                self.assertIn(f"slug {slug!r} 是保留名", out["error"])
        others = [
            ["agent-start", "--name", "w1", "--slug", "bin", "--pane", "w1:p1", "--dry-run"],
            ["brief", "--slug", "locks", "--name", "w1", "--repo", "x", "--wt", "x", "--deps-json", "x",
             "--task-file", "x", "--goal", "g", "--evidence", "e", "--dry-run"],
            ["integrate", "--repo", "x", "--slug", "baselines", "--target", "main", "--from", "b", "--dry-run"],
            ["review", "--slug", "pkg", "--name", "w1-rev", "--pane", "w1:p1", "--wt", "x", "--base", "HEAD", "--dry-run"],
            ["collect", "--slug", "src", "--name", "w1-rev", "--pane", "w1:p2"],
        ]
        for args in others:
            with self.subTest(args[0]):
                out = self.drover_json(*args, rc=1)
                self.assertIn("是保留名", out["error"])
        self.assertEqual(self.herdr_calls(), [])
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), ["config.json"])
        ok = self.drover_json("orch-start", "--slug", "pkg-x", "--name", "orch-x", "--request-file", str(request),
                              "--kind", "claude", "--dry-run")
        self.assertTrue(ok["ok"])


class OrchStatusTests(DroverTestCase):
    def orch(self, slug: str, name: str, status: str, parent: str = None, kind: str = "claude") -> None:
        d = self.state / slug
        d.mkdir(parents=True)
        (d / "orch.json").write_text(json.dumps({"slug": slug, "name": name, "kind": kind, "parent": parent,
                                                 "started": "11-06 09:00"}))
        (d / "rollup.md").write_text(f"# {slug}\n状态：{status}\n更新：11-06 10:00\n")

    def test_reads_orch_json(self) -> None:
        """orch-status 按 orch.json 列 orchestrators；需要换编排者 / 完成这些状态（未读）、agent 停下了 → needs_attention；
        orch- 开头却没有 orch.json 的活 agent 进 without_orch_json；子编排者要 --with-sub，退出的要 --all；
        退出了、rollup 又是完成的（收尾完关掉了）不进 needs_attention"""
        self.orch("t1", "orch-t1", "需要换编排者")
        self.orch("t2", "orch-t2", "进行中")
        self.orch("t2-shop", "orch-t2-shop", "等你决定", parent="t2")
        self.orch("t3", "orch-t3", "完成")  # agent 已退出
        self.set_agents(**{"orch-t1": {"status": "done"}, "orch-t2": {"status": "working"},
                           "orch-t2-shop": {"status": "idle"}, "orch-manual": {"status": "idle"},
                           "w1": {"status": "working"}})
        out = self.drover_json("orch-status")
        self.assertEqual(set(out), {"ok", "orchestrators", "without_orch_json", "needs_attention"})
        self.assertEqual([(r["slug"], r["name"], r["agent_status"], r["rollup_status"]) for r in out["orchestrators"]],
                         [("t1", "orch-t1", "done", "需要换编排者"), ("t2", "orch-t2", "working", "进行中")])
        self.assertEqual(out["needs_attention"], ["t1"])
        self.assertEqual([x["name"] for x in out["without_orch_json"]], ["orch-manual"])
        # 带"更新："行的旧 rollup 照样读（只是展示）；rollup_mtime 是文件修改时间
        self.assertEqual(out["orchestrators"][0]["rollup_updated"], "11-06 10:00")
        self.assertRegex(out["orchestrators"][0]["rollup_mtime"], r"^\d\d-\d\d \d\d:\d\d:\d\d$")
        full = self.drover_json("orch-status", "--all", "--with-sub")
        self.assertEqual([(r["slug"], r["agent_status"]) for r in full["orchestrators"]],
                         [("t1", "done"), ("t2", "working"), ("t2-shop", "idle"), ("t3", "gone")])
        self.assertEqual(full["needs_attention"], ["t1", "t2-shop"])

    def test_unread_summary_answered(self) -> None:
        """每行的 rollup_summary（"摘要："，没有就按状态从正文取）、unread（状态要处理、内容和
        drover rollup 读过的不同）、answered_after_rollup（drover prompt 转过答复、晚于 rollup）。needs_attention 只算未读的：
        读过就不算；按前缀匹配（"完成（已收尾）"也算，以前全等匹配漏了）；退出了的受阻算，退出了的完成不算；转过答复的不算"""
        rollups = {
            "t1": ("orch-t1", "等你决定", "摘要：要定 X\n\n## 需要你决定\n- 选 A 还是 B\n"),
            "t2": ("orch-t2", "完成（已收尾）", "\n## 结论\n目标：做看板\n- 推送了\n"),
            "t3": ("orch-t3", "完成", "\n## 结论\n- 旧任务\n"),
            "t4": ("orch-t4", "受阻", "\n## 结论\n- 卡在权限上\n"),
            "t5": ("orch-t5", "进行中", "\n## 当前进度\n- 读代码\n- 写自测\n"),
            "t6": ("orch-t6", "等你决定", "\n## 需要你决定\n- 已经转过答复\n"),
        }
        for slug, (name, status, body) in rollups.items():
            d = self.state / slug
            d.mkdir(parents=True)
            (d / "orch.json").write_text(json.dumps({"slug": slug, "name": name, "kind": "claude", "parent": None}))
            (d / "rollup.md").write_text(f"# {slug}\n状态：{status}\n{body}")
        self.main_rollup("--slug", "t6")
        (self.state / "t6" / "answered.json").write_text(json.dumps({"at": time.time() - 5,
                                                                     "rollup_digest": rollup_digest(self.state / "t6" / "rollup.md")}))
        self.set_agents(**{"orch-t1": {"status": "done"}, "orch-t2": {"status": "idle"}, "orch-t5": {"status": "working"},
                           "orch-t6": {"status": "done"}})
        out = self.drover_json("orch-status", "--all")
        rows = {r["slug"]: r for r in out["orchestrators"]}
        self.assertEqual({s: (r["rollup_summary"], r["unread"], r["answered_after_rollup"]) for s, r in rows.items()}, {
            "t1": ("要定 X", True, False), "t2": ("推送了", True, False), "t3": ("旧任务", True, False),
            "t4": ("卡在权限上", True, False), "t5": ("写自测", False, False), "t6": ("已经转过答复", False, True)})
        self.assertEqual(out["needs_attention"], ["t1", "t2", "t4"])
        self.drover("rollup", "--slug", "t1", env={"HERDR_ENV": "1", "HERDR_PANE_ID": "w2:p3"})  # 编排者读：不算主会话读过
        self.assertEqual(self.drover_json("orch-status", "--all")["needs_attention"], ["t1", "t2", "t4"])
        self.main_rollup("--slug", "t1")
        out = self.drover_json("orch-status", "--all")
        self.assertEqual(out["needs_attention"], ["t2", "t4"])
        self.assertFalse({r["slug"]: r for r in out["orchestrators"]}["t1"]["unread"])

    def test_unread_done_after_exit_needs_attention(self) -> None:
        """编排者写完"完成"就退出了、主会话还没读（orch-start 派发的，有时间线）→ 进 needs_attention；主会话读过这一版才算收尾完
        关掉的、不算；装上已读记录之前的老任务（没有时间线）算已读、不算"""
        self.orch("t1", "orch-t1", "完成")
        (self.state / "t1" / "timeline.jsonl").write_text(json.dumps({"at": time.time(), "event": "start"}) + "\n")
        self.orch("t2", "orch-t2", "完成")
        self.set_agents()
        self.assertEqual(self.drover_json("orch-status", "--all")["needs_attention"], ["t1"])
        self.main_rollup("--slug", "t1")
        self.assertEqual(self.drover_json("orch-status", "--all")["needs_attention"], [])

    def test_no_orch_json_no_rows(self) -> None:
        """一个 orch.json 都没有：orchestrators 为空，没有 without_orch_json 键（没有 orch- 开头的活 agent）"""
        self.set_agents(w1={"status": "working"})
        out = self.drover_json("orch-status")
        self.assertEqual(out, {"ok": True, "orchestrators": [], "needs_attention": []})

    def test_screen_status_and_blocked(self) -> None:
        """herdr 报 working、屏幕底部是后台子 agent 的确认框（真实屏幕）→ screen_status: blocked、进顶层 blocked，
        agent_status 仍是 herdr 的原值 working；herdr 自己报 blocked 的也进 blocked（不读屏幕）；done + 挂着 Monitor →
        screen_status: waiting-background(1)，needs_attention 仍按原值 done 算它；屏幕和原值一致的没有 screen_status；
        codex 编排者 working 时不读屏幕（引用的弹框文字会被误认）"""
        self.orch("t1", "orch-t1", "进行中")
        self.orch("t2", "orch-t2", "完成")
        self.orch("t3", "orch-t3", "完成")
        self.orch("t4", "orch-t4", "进行中")
        self.orch("t5", "orch-t5", "进行中", kind="codex")
        self.set_agents(**{"orch-t1": {"status": "working", "agent": "claude", "screen": SUBAGENT_DIALOG},
                           "orch-t2": {"status": "done", "screen": QUOTE_NAMED},
                           "orch-t3": {"status": "done", "screen": MONITOR},
                           "orch-t4": {"status": "blocked", "screen": SUBAGENT_DIALOG},
                           "orch-t5": {"status": "working", "agent": "codex", "screen": CODEX_QUOTE_WORKING}})
        out = self.drover_json("orch-status")
        self.assertEqual([(r["slug"], r["agent_status"], r.get("screen_status")) for r in out["orchestrators"]],
                         [("t1", "working", "blocked"), ("t2", "done", None), ("t3", "done", "waiting-background(1)"),
                          ("t4", "blocked", None), ("t5", "working", None)])
        self.assertEqual(out["blocked"], [{"slug": "t1", "name": "orch-t1"}, {"slug": "t4", "name": "orch-t4"}])
        self.assertEqual(out["needs_attention"], ["t2", "t3"])
        read = [c[2] for c in self.herdr_calls() if c[:2] == ["agent", "read"]]
        self.assertEqual(read, ["orch-t1", "orch-t2", "orch-t3"])

    def test_screen_read_failure_keeps_status(self) -> None:
        """读屏失败（herdr agent read 报错）不报错，按 herdr 的原值：没有 screen_status，也不进 blocked（没有这个键）"""
        self.orch("t1", "orch-t1", "进行中")
        self.orch("t2", "orch-t2", "完成")
        self.set_agents(**{"orch-t1": {"status": "working", "screen": SUBAGENT_DIALOG, "read_fail": True},
                           "orch-t2": {"status": "done", "screen": MONITOR, "read_fail": True}})
        out = self.drover_json("orch-status")
        self.assertEqual(set(out), {"ok", "orchestrators", "needs_attention"})
        self.assertEqual([(r["slug"], r["agent_status"], r.get("screen_status")) for r in out["orchestrators"]],
                         [("t1", "working", None), ("t2", "done", None)])
        self.assertEqual(out["needs_attention"], ["t2"])
        self.assertEqual(len([c for c in self.herdr_calls() if c[:2] == ["agent", "read"]]), 2)  # 确实去读了


class NameReuseTests(DroverTestCase):
    """编排者名被后来的任务复用（11-23 实际发生：新任务的 orch-oncall 刚起，watch --main 就报了两周前同名旧任务的 rollup:完成，
    orch-status --all 里旧任务也显示 working）。herdr 里叫这个名字的活 agent 只属于这个名字最新的那份 orch.json；新任务的记录在
    新 agent 出现在 herdr 里之前就写好；orch-start 还没返回的这一段，它既不算旧任务的、也不算退出了。"""

    NAME = "orch-x"

    def setUp(self) -> None:
        super().setUp()
        self.request = self.tmp / "request.md"
        self.request.write_text("# 请求\n\n用户原话：测试\n")
        command = self.home / ".claude" / "commands" / "drover.md"
        command.parent.mkdir(parents=True)
        command.write_text("---\nname: drover\n---\n")
        state = self.herdr_state()
        state["workspaces"] = [{"label": "orch", "workspace_id": "w9"}]
        self.set_herdr_state(state)

    def old_task(self, status: str = "完成") -> Path:
        """两周前的旧任务 old-task：编排者也叫 NAME、早就退出了，rollup 写了 status、主会话没读过，没有时间线（事故里那个旧任务
        就是这样：编排者不在时算收尾完关掉的，不盯）。"""
        d = self.state / "old-task"
        d.mkdir()
        (d / "orch.json").write_text(json.dumps(
            {"slug": "old-task", "name": self.NAME, "kind": "claude", "parent": None, "workspace_id": "w75",
             "tab_id": "w75:t7", "pane_id": "w75:p7", "started": "11-08 14:47"}, ensure_ascii=False, indent=2))
        (d / "rollup.md").write_text(f"# old-task\n状态：{status}\n\n## 结论\n- 两周前做完的\n")
        old = time.time() - 14 * 86400
        for path in d.iterdir():
            os.utime(path, (old, old))
        return d

    def will_start(self, name: Optional[str] = None) -> None:
        """假 herdr：下一次 agent start <name>（默认 NAME）起得来（停在空闲输入框）。"""
        state = self.herdr_state()
        state["starting"] = {name or self.NAME: {"status": "idle", "agent": "claude", "screen": IDLE_AFTER_START}}
        self.set_herdr_state(state)

    def orch_start(self, slug: str, *extra: str, name: Optional[str] = None, at_agent_start=None) -> dict:
        """在进程里跑 orch-start --name <name>（默认 NAME；假 herdr、假时钟），返回它的输出。at_agent_start(when)：herdr agent
        start 调用之前（"before"：agent 还没出现在 herdr 里）、返回之后（"after"：agent 已经在 herdr 里，orch-start 还没返回）各调一次。"""
        def setup(d) -> None:
            real = d.herdr

            def herdr(args, **kw):
                if at_agent_start is None or args[:2] != ["agent", "start"]:
                    return real(args, **kw)
                at_agent_start("before")
                result = real(args, **kw)
                at_agent_start("after")
                return result

            d.herdr = herdr

        p = self.drover_in_process("orch-start", "--slug", slug, "--name", name or self.NAME, "--kind", "claude",
                                   "--request-file", str(self.request), *extra, rc=None, setup=setup)
        return json.loads(p.stdout)

    def main_watch(self) -> list:
        """watch --main 跑 1 秒假时间（0.2 秒一轮），返回 EVENT 列表；什么都不用报时只有 EVENT timeout。"""
        rc, evs, _ = self.watch("--main", "--until-event", "--interval", "0.2", "--timeout", "1")
        self.assertEqual(rc, 0, evs)
        return evs

    def record(self, slug: str) -> dict:
        """这个任务的 orch.json，没有是 {}。"""
        meta = self.state / slug / "orch.json"
        return json.loads(meta.read_text()) if meta.exists() else {}

    def recorded_name(self, slug: str) -> Optional[str]:
        return self.record(slug).get("name")

    def owner(self, name: Optional[str] = None) -> Optional[Path]:
        """<name>（默认 NAME）现在算哪个任务的（watch --main、看板、rollup --name 都按它找），没有是 None。"""
        found = self.load_drover().latest_orch_metas().get(name or self.NAME)
        return found["dir"] if found else None

    def statuses(self) -> dict:
        """orch-status --all：任务 → (编排者名, herdr 里的状态)。"""
        return {r["slug"]: (r["name"], r["agent_status"])
                for r in self.drover_json("orch-status", "--all")["orchestrators"]}

    def task_with_live_orch(self, slug: str, status: str) -> Path:
        """现在的任务 <slug>：编排者也叫 NAME（复用了旧任务的名字）、活着停在空闲输入框，rollup 写了 status。"""
        d = self.state / slug
        d.mkdir()
        (d / "orch.json").write_text(json.dumps({"slug": slug, "name": self.NAME, "kind": "claude", "parent": None,
                                                 "started": "11-23 21:57"}))
        (d / "rollup.md").write_text(f"# {slug}\n状态：{status}\n\n## 结论\n- 上下文快满了\n")
        self.set_agents(**{self.NAME: {"status": "done", "screen": IDLE_AFTER_START}})
        return d

    def close_agent(self, name: str) -> None:
        """主会话关掉了 <name> 所在的 tab：它不在 herdr 里了。"""
        state = self.herdr_state()
        del state["agents"][name]
        self.set_herdr_state(state)

    def exit_right_after_start(self, when: str) -> None:
        """agent 起来又退出了：herdr agent start 一返回就把它从假 herdr 里拿掉。"""
        if when == "after":
            state = self.herdr_state()
            del state["agents"][self.NAME]
            self.set_herdr_state(state)

    def test_new_task_owns_reused_name_before_agent_appears(self) -> None:
        """旧任务（完成、未读、编排者不在）和新任务重名：新 agent 出现在 herdr 里之前新任务的 orch.json 就写好了；起的过程中
        （出现之前、出现之后）各跑一轮 watch --main 都不报——不报旧任务的 rollup:完成，也不把还没出现的新编排者报成 gone；
        起好以后这个名字算新任务的，watch --main 照样不报旧任务，旧任务目录里一个文件都没多"""
        old = self.old_task()
        files = sorted(p.name for p in old.iterdir())
        self.will_start()
        seen = {}

        def look(when: str) -> None:
            seen[when] = (self.recorded_name("new-task"), self.main_watch())

        out = self.orch_start("new-task", at_agent_start=look)
        self.assertTrue(out["ok"], out)
        self.assertEqual(seen, {"before": (self.NAME, ["EVENT timeout"]), "after": (self.NAME, ["EVENT timeout"])})
        self.assertEqual(self.owner(), self.state / "new-task")
        self.assertEqual(self.main_watch(), ["EVENT timeout"])
        self.assertEqual(sorted(p.name for p in old.iterdir()), files)

    def test_failed_start_leaves_no_record(self) -> None:
        """起不来（herdr agent start 报错、起来又退出了、名字被活着的 agent 占着）：新任务不留 orch.json（留着的话 watch --main 会报
        gone、主会话会去起替换的编排者），这个名字还是旧任务的；前两种 herdr agent start 调用时记录已经写了"""
        old = self.old_task()
        for n, case in enumerate(("herdr agent start 报错", "起来又退出了", "名字被占着")):
            with self.subTest(case):
                slug, seen, hook = f"new-{n}", {}, None
                state = self.herdr_state()
                state["fail"] = {"agent start": {"code": "agent_start_failed", "message": "boom"}} if "报错" in case else {}
                self.set_herdr_state(state)
                self.set_agents(**({self.NAME: {"status": "working"}} if case == "名字被占着" else {}))
                if case != "名字被占着":
                    self.will_start()

                    def hook(when: str, slug: str = slug, seen: dict = seen, case: str = case) -> None:
                        seen.setdefault(when, self.recorded_name(slug))
                        if case == "起来又退出了":
                            self.exit_right_after_start(when)

                out = self.orch_start(slug, at_agent_start=hook)
                self.assertFalse(out["ok"], out)
                self.assertFalse((self.state / slug / "orch.json").exists())
                self.assertEqual(self.owner(), old)
                if hook:
                    self.assertEqual(seen["before"], self.NAME)
                    self.assertEqual(self.main_watch(), ["EVENT timeout"])

    def test_failed_replacement_keeps_previous_record(self) -> None:
        """换编排者（resume）起不来：这个任务原来的 orch.json 一字不差（刚记进去的 retired_names 跟着整份恢复），修改时间也不变
        （同名取最新按它排）；herdr agent start 调用时记录已经换成新编排者的、被换下的名字记在 retired_names 里"""
        meta = self.state / "t1" / "orch.json"
        meta.parent.mkdir()
        meta.write_text(json.dumps({"slug": "t1", "name": "orch-t1", "kind": "claude", "default_kind": "claude",
                                    "parent": None, "model": None, "effort": "max", "workspace_id": "w9", "tab_id": "w9:t1",
                                    "pane_id": "w9:p1", "started": "11-20 09:00", "resume_reported_session": "s-old"},
                                   ensure_ascii=False, indent=2) + "\n")
        hour_ago = time.time_ns() - 3600 * 10**9
        os.utime(meta, ns=(hour_ago, hour_ago))
        before = (meta.read_bytes(), meta.stat().st_mtime_ns)
        for case in ("herdr agent start 报错", "起来又退出了"):
            with self.subTest(case):
                seen = {}
                state = self.herdr_state()
                state["fail"] = {"agent start": {"code": "agent_start_failed", "message": "boom"}} if "报错" in case else {}
                self.set_herdr_state(state)
                self.will_start()

                def hook(when: str, seen: dict = seen, case: str = case) -> None:
                    seen.setdefault(when, (self.recorded_name("t1"), self.record("t1").get("retired_names")))
                    if case == "起来又退出了":
                        self.exit_right_after_start(when)

                out = self.orch_start("t1", "--args", "resume t1", at_agent_start=hook)
                self.assertFalse(out["ok"], out)
                self.assertEqual(seen["before"], (self.NAME, ["orch-t1"]))
                self.assertEqual((meta.read_bytes(), meta.stat().st_mtime_ns), before)

    def test_replaced_name_does_not_fall_back_to_older_task(self) -> None:
        """换编排者时旧的还活着（路由规则：新的起好才关旧 tab），新的只能换个名字。任务的 orch.json 换成新名字以后，活着的旧名字
        不落回更早的同名任务：换的过程中、换好以后 watch --main 都不报旧任务的 rollup:完成，orch-status --all 里旧任务是 gone，
        rollup --name <旧名字> 找不到任务（不去读旧任务的），旧任务目录里一个文件都没多。换下的名字记在新记录的 retired_names 里：
        连着换（X → Y → Z）累积，同名再起（意外退出后 resume）不记"""
        old = self.old_task()
        files = sorted(p.name for p in old.iterdir())
        self.task_with_live_orch("cur-task", "需要换编排者")
        self.will_start("orch-y")
        seen = {}

        def look(when: str) -> None:
            seen[when] = self.main_watch()

        out = self.orch_start("cur-task", "--args", "resume cur-task", name="orch-y", at_agent_start=look)
        self.assertTrue(out["ok"], out)
        self.assertEqual(seen, {"before": ["EVENT timeout"], "after": ["EVENT timeout"]})
        self.assertEqual((self.recorded_name("cur-task"), self.record("cur-task")["retired_names"]), ("orch-y", [self.NAME]))
        self.assertEqual(self.statuses(), {"cur-task": ("orch-y", "working"), "old-task": (self.NAME, "gone")})
        self.assertEqual(self.main_watch(), ["EVENT orch-y rollup:需要换编排者"])
        self.assertIsNone(self.owner())
        self.assertIn("找不到编排者", self.main_rollup("--name", self.NAME, rc=1).stdout)
        self.assertEqual(sorted(p.name for p in old.iterdir()), files)
        self.will_start("orch-z")
        self.assertTrue(self.orch_start("cur-task", "--args", "resume cur-task", name="orch-z")["ok"])
        self.assertEqual(self.record("cur-task")["retired_names"], [self.NAME, "orch-y"])
        self.close_agent("orch-z")
        self.will_start("orch-z")
        self.assertTrue(self.orch_start("cur-task", "--args", "resume cur-task", name="orch-z")["ok"])
        self.assertEqual((self.recorded_name("cur-task"), self.record("cur-task")["retired_names"]),
                         ("orch-z", [self.NAME, "orch-y"]))
        self.assertEqual(self.statuses(), {"cur-task": ("orch-z", "working"), "old-task": (self.NAME, "gone")})

    def test_later_task_takes_over_retired_name(self) -> None:
        """换下来的名字，旧 tab 关掉以后被新任务再用：名字归新任务（它的记录更新），换过编排者的任务照旧按现在的名字算，
        更早的同名旧任务还是 gone，watch --main 什么都不报"""
        self.old_task()
        self.task_with_live_orch("cur-task", "进行中")
        self.will_start("orch-y")
        self.assertTrue(self.orch_start("cur-task", "--args", "resume cur-task", name="orch-y")["ok"])
        self.close_agent(self.NAME)
        self.will_start()
        self.assertTrue(self.orch_start("t-task")["ok"])
        self.assertEqual((self.owner(), self.owner("orch-y")), (self.state / "t-task", self.state / "cur-task"))
        self.assertEqual((self.record("cur-task")["retired_names"], self.record("t-task")["retired_names"]), ([self.NAME], []))
        self.assertEqual(self.statuses(), {"cur-task": ("orch-y", "working"), "old-task": (self.NAME, "gone"),
                                           "t-task": (self.NAME, "working")})
        self.assertEqual(self.main_watch(), ["EVENT timeout"])

    def test_orch_status_only_latest_record_alive(self) -> None:
        """orch-status：同名的两份 orch.json，活着的 agent 只算最新那份的——--all 里旧任务是 gone、新任务是 herdr 报的状态，
        不带 --all 只列新任务；旧任务有时间线（orch-start 派发的）、完成没读过时进 needs_attention（以前被算成 working、不提）"""
        old = self.old_task()
        new = self.state / "new-task"
        new.mkdir()
        (new / "orch.json").write_text(json.dumps({"slug": "new-task", "name": self.NAME, "kind": "claude", "parent": None,
                                                   "started": "11-23 21:57"}))
        (new / "rollup.md").write_text("# new-task\n状态：进行中\n")
        self.set_agents(**{self.NAME: {"status": "working"}})
        full = self.drover_json("orch-status", "--all")
        self.assertEqual([(r["slug"], r["name"], r["agent_status"]) for r in full["orchestrators"]],
                         [("new-task", self.NAME, "working"), ("old-task", self.NAME, "gone")])
        self.assertEqual(set(full), {"ok", "orchestrators", "needs_attention"})
        self.assertEqual(full["needs_attention"], [])
        self.assertEqual([r["slug"] for r in self.drover_json("orch-status")["orchestrators"]], ["new-task"])
        (old / "timeline.jsonl").write_text(json.dumps({"at": time.time() - 14 * 86400, "event": "start"}) + "\n")
        self.assertEqual(self.drover_json("orch-status", "--all")["needs_attention"], ["old-task"])


class WorkerAgentStartTests(DroverTestCase):
    def test_worker_session_name(self) -> None:
        """worker 的 claude 会话名是 worker-<slug>（--pane 和 --split-from 两种）；codex worker 不带 --name"""
        out = self.drover_json("agent-start", "--name", "w1", "--kind", "claude", "--slug", "s1", "--pane", "w1:p1",
                               "--dry-run")
        self.assertIn(f"--name worker-s1 --add-dir {self.state / 's1'}", out["planned"][0])
        split = self.drover_json("agent-start", "--name", "w2", "--kind", "claude", "--slug", "s1", "--split-from", "w1:p1",
                                 "--wt", str(self.work), "--dry-run")
        self.assertIn("--name worker-s1", split["planned"][1])
        self.assertEqual((split["kind"], split["kind_source"]), ("claude", "explicit"))
        codex = self.drover_json("agent-start", "--name", "w3", "--kind", "codex", "--slug", "s1", "--pane", "w1:p1",
                                 "--dry-run")
        self.assertNotIn("--name", codex["planned"][0].split(" -- ", 1)[1])
        self.assertIsNone(OLD_NAME_RE.search(json.dumps([out, split, codex], ensure_ascii=False)))
        self.assertFalse((self.state / "s1").exists())  # dry-run 不建任务目录

    def test_kind_defaults_to_main_session(self) -> None:
        """不给 --kind 时 worker 用任务 orch.json 的 default_kind（主会话的宿主），不看调用方（编排者）；没有 orch.json
        （主会话直接编排）时跟调用方 pane；都认不出就报错让加 --kind；给了 --kind 照用"""
        dry = ("--pane", "w1:p1", "--dry-run")
        set_caller(self, "claude")  # 主会话是 codex、用户写了 --orch claude：编排者跑在 claude 里
        (self.state / "s2").mkdir()
        (self.state / "s2" / "orch.json").write_text(json.dumps({"slug": "s2", "kind": "claude", "default_kind": "codex"}))
        out = self.drover_json("agent-start", "--name", "w1", "--slug", "s2", *dry)
        self.assertEqual((out["kind"], out["kind_source"]), ("codex", "orch"))
        self.assertIn("herdr agent start w1 --kind codex --pane w1:p1", out["planned"][0])
        explicit = self.drover_json("agent-start", "--name", "w1", "--slug", "s2", "--kind", "claude", *dry)
        self.assertEqual((explicit["kind"], explicit["kind_source"]), ("claude", "explicit"))
        set_caller(self, "codex")  # 主会话直接编排（任务没有 orch.json），主会话是 codex
        direct = self.drover_json("agent-start", "--name", "w2", "--slug", "s3", *dry)
        self.assertEqual((direct["kind"], direct["kind_source"]), ("codex", "caller"))
        self.assertIn("herdr agent start w2 --kind codex --pane w1:p1", direct["planned"][0])
        del self.env["HERDR_PANE_ID"]
        out = self.drover_json("agent-start", "--name", "w2", "--slug", "s3", *dry, rc=1)
        self.assertIn("没有 default_kind", out["error"])
        self.assertIn("加 --kind claude|codex", out["error"])
        self.assertFalse((self.state / "s3").exists())


class ModelEffortConfigTests(DroverTestCase):
    """编排者、worker、复审的模型和 effort 可以在 config.json 配（claude_model / claude_effort / codex_effort）；
    Codex 主会话线程没有显式覆盖时优先于兼容内置默认；Claude 仍是 opus[1m] + xhigh，命令行的 --effort 优先于 config。"""

    def setUp(self) -> None:
        super().setUp()
        self.request = self.tmp / "request.md"
        self.request.write_text("# 请求\n")
        for path in (self.home / ".claude" / "commands" / "drover.md",
                     self.home / ".codex" / "skills" / "drover" / "SKILL.md"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("---\nname: drover\n---\n")

    def configure(self, **keys: str) -> None:
        config = self.state / "config.json"
        config.write_text(json.dumps({**json.loads(config.read_text()), **keys}))

    def agent_args(self, kind: str, *extra: str) -> str:
        """agent-start --dry-run 计划里 herdr agent start 的 -- 后面那段（交给 claude / codex 的参数）"""
        out = self.drover_json("agent-start", "--name", "w1", "--kind", kind, "--slug", "s1", "--pane", "w1:p1",
                               "--dry-run", *extra)
        return out["planned"][0].split(" -- ", 1)[1]

    def orch_args(self, kind: str, *extra: str) -> str:
        out = self.drover_json("orch-start", "--slug", "t1", "--name", "orch-t1", "--request-file", str(self.request),
                               "--kind", kind, "--dry-run", *extra)
        return next(p for p in out["planned"] if p.startswith("herdr agent start")).split(" -- ", 1)[1]

    def review_args(self) -> list:
        """review 起只读 codex 的参数（split_pane、start_agent 换成假的，只看传了什么）"""
        d = self.load_drover()
        d.split_pane = lambda pane, wt: "w1:p9"
        d.start_agent = lambda name, kind, pane, args, dry_run: {"ok": True, "args": args}
        return d.spawn_reviewer("w1:p1", str(self.work), "rev1")["args"]

    def test_codex_main_thread_defaults_are_used_by_all_launch_plans(self) -> None:
        """Codex 主会话线程的有效值覆盖兼容内置默认，并传到编排者、worker 和复审。"""
        self.set_main_codex_session()
        for args in (self.agent_args("codex"), self.orch_args("codex")):
            self.assertIn("-m gpt-6.3-astra", args)
            self.assertTrue(args.endswith("-c model_reasoning_effort=ultra"), args)
        self.assertEqual(self.review_args()[-4:],
                         ["-m", "gpt-6.3-astra", "-c", "model_reasoning_effort=ultra"])

    def test_codex_main_thread_does_not_change_claude_defaults(self) -> None:
        """Codex 主会话元数据不泄漏到 Claude worker 或编排者。"""
        self.set_main_codex_session()
        self.assertTrue(self.agent_args("claude").startswith(
            "--model 'opus[1m]' --effort xhigh --permission-mode acceptEdits "))
        self.assertTrue(self.orch_args("claude").startswith(
            "--model 'opus[1m]' --effort xhigh --permission-mode acceptEdits "))

    def test_defaults_unchanged(self) -> None:
        """config 没配：claude 是 --model 'opus[1m]' --effort xhigh，codex 是 -c model_reasoning_effort=xhigh、不带 --model"""
        self.assertTrue(self.agent_args("claude").startswith(
            "--model 'opus[1m]' --effort xhigh --permission-mode acceptEdits --name worker-s1 "))
        self.assertTrue(self.orch_args("claude").startswith(
            "--model 'opus[1m]' --effort xhigh --permission-mode acceptEdits --name orch-t1 "))
        for args in (self.agent_args("codex"), self.orch_args("codex")):
            self.assertTrue(args.endswith(" -c model_reasoning_effort=xhigh"), args)
            self.assertNotIn("--model", args)
        self.assertEqual(self.review_args()[-2:], ["-c", "model_reasoning_effort=xhigh"])

    def test_config_used(self) -> None:
        """config 配了就用配的：worker、编排者、复审都认"""
        self.configure(claude_model="sonnet", claude_effort="high", codex_effort="medium")
        self.assertTrue(self.agent_args("claude").startswith("--model sonnet --effort high --permission-mode acceptEdits "))
        self.assertTrue(self.orch_args("claude").startswith("--model sonnet --effort high --permission-mode acceptEdits "))
        for args in (self.agent_args("codex"), self.orch_args("codex")):
            self.assertTrue(args.endswith(" -c model_reasoning_effort=medium"), args)
            self.assertNotIn("sonnet", args)
        self.assertEqual(self.review_args()[-2:], ["-c", "model_reasoning_effort=medium"])
        # 只配模型：effort 照旧是默认值
        self.configure(claude_effort="", codex_effort="")
        self.assertTrue(self.agent_args("claude").startswith("--model sonnet --effort xhigh "))
        self.assertTrue(self.agent_args("codex").endswith(" -c model_reasoning_effort=xhigh"))

    def test_effort_flag_wins(self) -> None:
        """命令行的 --effort 优先于 config（模型照用 config 的）"""
        self.configure(claude_model="sonnet", claude_effort="high", codex_effort="medium")
        self.assertTrue(self.agent_args("claude", "--effort", "max").startswith("--model sonnet --effort max "))
        self.assertTrue(self.orch_args("claude", "--effort", "max").startswith("--model sonnet --effort max "))
        self.assertTrue(self.agent_args("codex", "--effort", "low").endswith(" -c model_reasoning_effort=low"))
        self.assertTrue(self.orch_args("codex", "--effort", "low").endswith(" -c model_reasoning_effort=low"))


class PromptTests(DroverTestCase):
    """发 prompt 带 --until working（working / idle / done / blocked 四种都写明），看到开工就返回，不再固定等满 30 秒；
    herdr 的错误码（timeout / agent_prompt_stalled / agent_blocked）照旧按 PROMPT_HINTS 给 hint。真实 herdr 实测的返回时机：
    空闲 agent 0.4–0.6 秒返回 working，卡在确认框上的立刻报 agent_blocked。"""

    UNTIL = ["--wait", "--until", "working", "--until", "idle", "--until", "done", "--until", "blocked"]

    def fake_herdr(self, d, reply) -> list:
        calls: list = []

        def herdr(args, timeout=None):
            calls.append(args)
            if args[:2] == ["agent", "prompt"]:
                return reply
            if args[:2] == ["agent", "get"]:
                return True, {"agent": {"name": args[2], "agent_status": "working"}}
            return False, {"code": "unexpected", "message": " ".join(args)}

        d.herdr = herdr
        return calls

    def test_returns_when_working(self) -> None:
        """herdr 返回 agent_prompted + working → outcome started、ok；命令带四个 --until 和默认 30000 的上限"""
        d = self.load_drover()
        calls = self.fake_herdr(d, (True, {"agent": {"name": "w1", "agent_status": "working"}, "type": "agent_prompted"}))
        self.assertEqual(d.send_prompt("w1", "hello", d.PROMPT_TIMEOUT_MS),
                         {"ok": True, "outcome": "started", "status": "working"})
        self.assertEqual(calls, [["agent", "prompt", "w1", "hello", *self.UNTIL, "--timeout", "30000"]])

    def test_other_outcomes_keep_hints(self) -> None:
        """很快停下 → settled（带 status）；timeout 仍算 ok（交给 watch）；stalled / blocked 不 ok，hint 取 PROMPT_HINTS"""
        d = self.load_drover()
        cases = [
            ((True, {"agent": {"agent_status": "done"}}), True, "settled"),
            ((False, {"code": "timeout", "message": "timed out waiting for agent status"}), True, "timeout"),
            ((False, {"code": "agent_prompt_stalled", "message": "prompt did not start"}), False, "agent_prompt_stalled"),
            ((False, {"code": "agent_blocked", "message": "agent w1 is blocked and requires interactive input"}),
             False, "agent_blocked"),
        ]
        for reply, ok, outcome in cases:
            with self.subTest(outcome):
                self.fake_herdr(d, reply)
                sent = d.send_prompt("w1", "hello", 5000)
                self.assertEqual((sent["ok"], sent["outcome"]), (ok, outcome))
                if outcome == "settled":
                    self.assertEqual(sent["status"], "done")
                else:
                    self.assertEqual(sent["hint"], d.PROMPT_HINTS[outcome])
                    self.assertEqual(sent["message"], reply[1]["message"])

    def test_dry_run_plans_match(self) -> None:
        """prompt、orch-start 的 --dry-run 写的是同一组等待参数；prompt 的默认上限就是 PROMPT_TIMEOUT_MS"""
        d = self.load_drover()
        out = self.drover_json("prompt", "--name", "w1", "--text", "开始", "--dry-run")
        self.assertEqual(out["planned"], [f"herdr agent prompt w1 <--text 的内容，2 字符> {' '.join(self.UNTIL)} "
                                          f"--timeout {d.PROMPT_TIMEOUT_MS}"])
        command = self.home / ".claude" / "commands" / "drover.md"
        command.parent.mkdir(parents=True)
        command.write_text("# drover\n")
        request = self.tmp / "request.md"
        request.write_text("# 请求\n")
        orch = self.drover_json("orch-start", "--slug", "t9", "--name", "orch-t9", "--request-file", str(request),
                                "--kind", "claude", "--dry-run")
        self.assertEqual(orch["planned"][-1], f"herdr agent prompt orch-t9 <开场 prompt> {' '.join(self.UNTIL)} "
                                              f"--timeout {d.PROMPT_TIMEOUT_MS}")


class FlowDocsTests(DroverTestCase):
    """编排者的流程文档：主干 flow/dispatch.md（开场整份读）和走到那一步才读的几份。"""

    TRUNK_LIMIT = 25_000  # 字符。开场和每次自动压缩后都整份读主干，按步骤拆开就是为了让它小
    NOT_STEPS = {"dispatch.md", "routing.md", "coding-rules.md"}  # 主干自己；主会话的路由规则；brief 自动追加给 worker 的编码规范
    ROW_RE = re.compile(r"^\| (.+?) \| `~/\.drover/pkg/flow/([a-z-]+\.md)` \| (.+?) \|$", re.M)

    def setUp(self) -> None:
        super().setUp()
        self.trunk = (FLOW / "dispatch.md").read_text()

    def test_trunk_stays_small(self) -> None:
        """主干不超过上限"""
        self.assertLessEqual(len(self.trunk), self.TRUNK_LIMIT,
                             f"flow/dispatch.md 有 {len(self.trunk)} 字符，超过上限 {self.TRUNK_LIMIT}：新规则放进对应步骤的那一份"
                             "（看主干开头的目录），主干只留全程都要守的和摸底、出计划要用的")

    def test_index_matches_files(self) -> None:
        """主干开头的目录：每一行的文件都在；flow/ 下除了 NOT_STEPS 每一份都在目录里、只出现一行；目录在核心原则之前（自动压缩后
        Claude Code 只带回技能正文的前 5,000 token）；除了目录，主干正文在对应的位置也写了先读它"""
        index, _, rest = self.trunk.partition("**核心原则**")
        names = [name for _, name, _ in self.ROW_RE.findall(index)]
        self.assertEqual(sorted(names), sorted({p.name for p in FLOW.glob("*.md")} - self.NOT_STEPS))
        self.assertEqual([n for n in names if f"~/.drover/pkg/flow/{n}" not in rest], [])
        self.assertLess(len(index), 3_000)

    def test_reminders_point_into_index(self) -> None:
        """命令输出里提醒先读的每一份（FLOW_READS）都在目录里；目录里除了 sub-orch.md（起之前就要读，没有命令进入那一步）都有命令提醒"""
        names = {name for _, name, _ in self.ROW_RE.findall(self.trunk)}
        reads = {name for steps in self.load_drover().FLOW_READS.values() for _, name in steps}
        self.assertEqual(names - reads, {"sub-orch.md"})
        self.assertEqual(reads - names, set())

    def test_section_numbers_survive(self) -> None:
        """拆开以后节号不变：正文按"第 N 节"引用的每一节，在主干有标题（原文或占位），内容在哪一份只有一处"""
        heads = {name: set(re.findall(r"^#{2,3} (?:.*?、)?(\d(?:\.\d)?)[. ]", (FLOW / name).read_text(), re.M))
                 for name in ("spawn.md", "track.md", "accept.md", "report.md")}
        self.assertEqual(heads, {"spawn.md": {"3", "3.1", "3.2", "4", "5", "5.1"}, "track.md": {"6", "6.2", "7"},
                                 "accept.md": {"6.1"}, "report.md": {"9"}})
        titles = " ".join(line for line in self.trunk.splitlines() if line.startswith("#"))
        for number in ("0", "1", "1.1", "2", "3", "4", "5", "5.1", "6", "6.1", "6.2", "7", "8", "9", "9.1"):
            self.assertRegex(titles, rf"(?<![\d.]){re.escape(number)}(?:\.? )", number)

    def test_codex_appendix_in_skill(self) -> None:
        """附录 B 只有 Codex 用：在 drover 技能里，主干只留一句指过去"""
        skill = (PKG / "codex" / "skills" / "drover" / "SKILL.md").read_text()
        self.assertIn("\n## 附录 B：Codex\n", skill)
        self.assertIn("drover watch --until-event --timeout 1500", skill)
        self.assertNotIn("--until-event --timeout", self.trunk)
        self.assertIn("~/.codex/skills/drover/SKILL.md", self.trunk.partition("## 附录 B：Codex")[2])


class ResidueTests(unittest.TestCase):
    def test_no_old_names_in_cli(self) -> None:
        """bin/drover 里没有旧名字；dispatch 只剩改名时特意不改的那几个（flow/dispatch.md、<slug>/dispatch.md、
        DISPATCH_DOC、=== DISPATCH RESULT ===、# dispatch: <slug>）；argparse 的 prog 是 drover，子命令是 orch-start / orch-status"""
        text = DROVER.read_text()
        self.assertEqual(OLD_NAME_RE.findall(text), [])
        leftover = [line for line in KEEP_DISPATCH_RE.sub("", text).splitlines() if "dispatch" in line.lower()]
        self.assertEqual(leftover, [])
        self.assertIn('prog="drover"', text)
        self.assertIn('"orch-start": cmd_orch_start', text)
        self.assertIn('"orch-status": cmd_orch_status', text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
