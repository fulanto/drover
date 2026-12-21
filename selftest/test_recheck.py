"""accept --integration 每条检查记下结果，再跑时按"这条命令上一遍全量之后改了哪些文件"自动定全量 / 补跑 / 沿用：编排者每次照传
同一份完整的 --verify / --verify-baseline。全量 vitest → vitest related（只按导入图选测试），eslint 只查改动的文件（加上上一遍
报错的），构建和 dryer 沿用，tsc 和认不出的照原样跑，只改文档的都不跑；依赖 / 配置 / 测试初始化文件变了、删了非文档文件、
--full、有没提交的改动时照原样全量跑；上一遍全量没过的把失败所在的文件补进补跑范围，失败清单拿不全的照原样跑；related
一个测试都没选中的沿用上一遍全量。每条的结果记进 <slug>/checks-<仓库>@<目标>.jsonl（试集成和正式集成共用），推送记录写明
每条检查的全量在哪一版、补跑在哪一版。

都经真入口（子进程 bin/drover accept / integrate / push）。假 vitest 的 related 按 fake-vitest.json 的 related（源文件 → 测试
文件）当导入图；fake-*.json 写进源仓库的 info/exclude，集成 worktree 保持干净。假 dryer 同 test_quality（每次调用记一行）。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from selftest_repos import IntegrationCase
from test_quality import FAKE_DRYER_PY
from test_trial import TrialCase

VERIFY = ("vitest run", "eslint src", "vite build", "tsc --noEmit")
FILES = {
    "package.json": '{"name": "shop"}\n',
    "vitest.config.ts": "export default {}\n",
    "src/a.ts": "export const a = 1\n",
    "src/a.test.ts": "import { a } from './a'\n",
    "src/b.ts": "export const b = 1\n",
    "src/b.test.ts": "import { b } from './b'\n",
    "src/c.ts": "export const c = 1\n",  # 没有测试导入它
}
RELATED = {"src/a.ts": ["src/a.test.ts"], "src/b.ts": ["src/b.test.ts"]}
RELATED_NOTE_HEAD = "补跑按导入图选测试（vitest related）：直接读文件的测试（源码守卫、fixture、迁移、快照这类）这次没跑，第一遍全量跑过"


class RecheckCase(IntegrationCase):
    def setUp(self) -> None:
        super().setUp()
        (self.src / ".git" / "info").mkdir(exist_ok=True)
        (self.src / ".git" / "info" / "exclude").write_text("fake-*.json\n")
        dryer = self.state / "tools" / "dryer" / ".venv" / "bin" / "python"
        dryer.parent.mkdir(parents=True)
        dryer.write_text(FAKE_DRYER_PY.replace("{python}", sys.executable, 1))
        dryer.chmod(0o755)
        (self.state / "tools" / "dryer" / "spec.json").write_text("[]")
        self.a = self.item("a", FILES)

    def specs(self, wt: Path, vitest: dict = None, eslint: dict = None) -> None:
        self.write_spec(wt, "vitest", {"related": RELATED, **(vitest or {})})
        self.write_spec(wt, "eslint", eslint or {})

    def accept(self, wt: Path, *extra: str, verify: tuple = VERIFY, baseline: tuple = (), base: str = "HEAD",
               save: str = "accept-integrate-shop.json") -> dict:
        args = ["accept", "--wt", str(wt), "--base", base, "--integration", "--save", str(self.state / self.SLUG / save),
                *extra]
        for c in verify:
            args += ["--verify", c]
        for c in baseline:
            args += ["--verify-baseline", c]
        return self.drover_json(*args)

    @staticmethod
    def modes(res: dict) -> dict:
        return {v["command"]: v["recheck"]["mode"] for v in res["verify"]}

    @staticmethod
    def entry(res: dict, command: str) -> dict:
        return next(v for v in res["verify"] if v["command"] == command)

    def calls_since(self, mark: int) -> list:
        return [(c["tool"], c["args"]) for c in self.tool_calls()[mark:]]

    @staticmethod
    def related(wt: Path, *files: str) -> list:
        """补跑的 vitest 收到的参数：related --run 加上绝对路径（vitest 按它的 root 解析传入的路径）。"""
        return ["related", "--run", *[str(wt / f) for f in files]]

    def dryer_calls(self) -> int:
        log = self.state / "tools" / "dryer" / "calls.log"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def checks(self) -> list:
        path = self.state / self.SLUG / f"checks-{self.REPO}@main.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class RecheckTests(RecheckCase):
    def setUp(self) -> None:
        super().setUp()
        self.wt = Path(self.integrate(self.a)["worktree_path"])
        self.specs(self.wt)

    def first(self) -> dict:
        res = self.accept(self.wt)
        self.assertFalse(res["verify_failed"], res)
        return res

    def test_first_run_full_and_recorded(self) -> None:
        """第一遍：每条都照原样全量跑（原因：还没有全量跑过的记录），dryer 跑一次；检查记录追加一行，带树、提交、每条的键、
        模式、过没过，查重的模式和结论；集成状态的 check 带每条的全量在哪一版（就是这一遍）"""
        res = self.first()
        self.assertEqual(set(self.modes(res).values()), {"全量"})
        self.assertIn("第一遍", self.entry(res, "vitest run")["recheck"]["reason"])
        self.assertEqual(sorted(self.calls_since(0)), [("eslint", ["src"]), ("tsc", ["--noEmit"]), ("vite", ["build"]),
                                                       ("vitest", ["run"])])  # 几条同时跑，先后不定
        self.assertEqual(self.dryer_calls(), 1)
        [line] = self.checks()
        tree = self.git(self.wt, "rev-parse", "HEAD^{tree}")
        self.assertEqual((line["tree"], line["head"], line["where"], line["clean"]), (tree, self.head(self.wt), "integrate", True))
        self.assertEqual([(c["key"], c["mode"], c["ok"]) for c in line["commands"]],
                         [(c, "全量", True) for c in VERIFY])
        self.assertEqual(line["duplicates"]["mode"], "全量")
        self.assertEqual(res["integration_check"]["checks_file"], str(self.state / self.SLUG / "checks-shop@main.jsonl"))
        check = self.load_state()["check"]
        self.assertTrue(check["passed"])
        self.assertEqual({c["mode"] for c in check["commands"]}, {"全量"})
        self.assertEqual(check["commands"][0]["full"]["tree"], tree)
        self.assertIsNone(check["commands"][0]["recheck"])

    def test_docs_only_reuses_everything_and_push_accepts(self) -> None:
        """之后只改了 .md：一条都不跑（全部沿用、dryer 也沿用），这一遍通过；push 认它，推送记录里每条的全量是第一遍那棵树"""
        self.first()
        first_tree = self.git(self.wt, "rev-parse", "HEAD^{tree}")
        self.commit(self.wt, "docs", {"README.md": "# shop\nmore\n", "docs/guide.md": "guide\n"})
        mark = len(self.tool_calls())
        res = self.accept(self.wt)
        self.assertEqual(set(self.modes(res).values()), {"沿用"}, res["verify"])
        self.assertEqual(self.entry(res, "vitest run")["recheck"]["reason"], "只改了文档")
        self.assertEqual(self.calls_since(mark), [])
        self.assertEqual(self.dryer_calls(), 1)
        self.assertEqual(res["duplicates"]["recheck"]["mode"], "沿用")
        self.assertFalse(res["verify_failed"])
        self.assertTrue(res["integration_check"]["passed"], res["integration_check"])
        pushed = self.push(self.wt)
        self.assertTrue(pushed["pushed"] and pushed["verified"], pushed)
        commands = self.records()[-1]["check"]["commands"]
        self.assertEqual([(c["command"], c["mode"], c["full"]["tree"], c["recheck"]) for c in commands],
                         [(c, "沿用", first_tree, None) for c in VERIFY])

    def test_source_change_rechecks_and_push_records_versions(self) -> None:
        """改了一个源文件：vitest 换成 related 只带这个文件、eslint 只查它、构建和 dryer 沿用、tsc 照原样跑；vitest 那条带
        "按导入图选测试"的说明（--brief、accept-summary 也有）；推送记录写明全量在第一遍那一版、补跑在这一版"""
        self.first()
        first = (self.git(self.wt, "rev-parse", "HEAD^{tree}"), self.head(self.wt))
        self.commit(self.wt, "fix a", {"src/a.ts": "export const a = 2\n"})
        mark = len(self.tool_calls())
        brief = self.accept(self.wt, "--brief")
        res = json.loads((self.state / self.SLUG / "accept-integrate-shop.json").read_text())
        self.assertEqual(self.modes(res), {"vitest run": "补跑", "eslint src": "补跑", "vite build": "沿用",
                                           "tsc --noEmit": "全量"})
        self.assertEqual(sorted(self.calls_since(mark)), [("eslint", ["src/a.ts"]), ("tsc", ["--noEmit"]),
                                                          ("vitest", self.related(self.wt, "src/a.ts"))])
        vitest = self.entry(res, "vitest run")
        ran = "vitest " + " ".join(self.related(self.wt, "src/a.ts"))
        self.assertEqual(vitest["recheck"]["ran"], ran)
        self.assertTrue(vitest["recheck"]["note"].startswith(RELATED_NOTE_HEAD), vitest["recheck"])
        self.assertEqual(vitest["recheck"]["anchor"]["tree"], first[0])
        self.assertEqual(vitest["tests"]["passed"], 10)
        self.assertEqual(self.entry(res, "tsc --noEmit")["recheck"]["reason"], "tsc 照原样跑：类型检查看整个项目")
        self.assertEqual(self.dryer_calls(), 1)
        self.assertFalse(res["verify_failed"])
        rc = next(v for v in brief["verify"] if v["command"] == "vitest run")["recheck"]
        self.assertTrue(rc["note"].startswith(RELATED_NOTE_HEAD), rc)
        self.assertEqual((rc["mode"], rc["ran"]), ("补跑", ran))
        self.assertIn(first[0][:9], rc["full_on"])
        self.assertEqual(brief["recheck"], "全量 1 / 补跑 2 / 沿用 1")
        summary = self.drover_json("accept-summary", str(self.state / self.SLUG / "accept-integrate-shop.json"))
        self.assertEqual((summary["recheck"], summary["verify"][0]["recheck"]), (brief["recheck"], rc))
        pushed = self.push(self.wt)
        self.assertTrue(pushed["pushed"] and pushed["verified"], pushed)
        commands = {c["command"]: c for c in self.records()[-1]["check"]["commands"]}
        here = (self.git(self.wt, "rev-parse", "HEAD^{tree}"), self.head(self.wt))
        self.assertEqual((commands["vitest run"]["full"]["tree"], commands["vitest run"]["full"]["head"]), first)
        self.assertEqual((commands["vitest run"]["recheck"]["tree"], commands["vitest run"]["recheck"]["head"]), here)
        self.assertEqual((commands["vite build"]["mode"], commands["vite build"]["full"]["tree"],
                          commands["vite build"]["recheck"]), ("沿用", first[0], None))
        self.assertEqual((commands["tsc --noEmit"]["mode"], commands["tsc --noEmit"]["full"]["tree"],
                          commands["tsc --noEmit"]["recheck"]), ("全量", here[0], None))

    def test_docs_after_passing_recheck_reuses_it(self) -> None:
        """补跑通过之后只改了文档：沿用那次补跑（不再跑一遍同样的 related），推送记录的 recheck 指向真补跑的那一版"""
        self.first()
        self.commit(self.wt, "fix a", {"src/a.ts": "export const a = 2\n"})
        self.accept(self.wt)
        rechecked = self.git(self.wt, "rev-parse", "HEAD^{tree}")
        self.commit(self.wt, "docs", {"README.md": "# shop\nmore\n"})
        mark = len(self.tool_calls())
        res = self.accept(self.wt)
        self.assertEqual(self.modes(res), {"vitest run": "沿用", "eslint src": "沿用", "vite build": "沿用",
                                           "tsc --noEmit": "沿用"})
        self.assertEqual(self.calls_since(mark), [])
        self.assertEqual(self.entry(res, "vitest run")["recheck"]["rechecked"]["tree"], rechecked)
        self.assertTrue(self.entry(res, "vitest run")["recheck"]["note"].startswith(RELATED_NOTE_HEAD))
        commands = {c["command"]: c for c in self.load_state()["check"]["commands"]}
        self.assertEqual(commands["vitest run"]["recheck"]["tree"], rechecked)

    def test_config_changes_run_everything_full(self) -> None:
        """package.json、vitest 配置变了：每条都照原样全量跑（原因列出文件），dryer 也重跑"""
        self.first()
        for n, (path, text) in enumerate((("package.json", '{"name": "shop", "v": 2}\n'),
                                          ("vitest.config.ts", "export default { test: {} }\n")), start=2):
            with self.subTest(path=path):
                self.commit(self.wt, f"change {path}", {path: text, "src/a.ts": f"export const a = {n}\n"})
                mark = len(self.tool_calls())
                res = self.accept(self.wt)
                self.assertEqual(set(self.modes(res).values()), {"全量"})
                self.assertIn(path, self.entry(res, "vite build")["recheck"]["reason"])
                self.assertEqual(sorted(t for t, _ in self.calls_since(mark)), ["eslint", "tsc", "vite", "vitest"])
                self.assertEqual(self.dryer_calls(), n)

    def test_eslint_failure_then_fixed(self) -> None:
        """第一遍 eslint 在 src/b.ts 报错（失败所在的文件记下）；修好、又改了 src/a.ts：eslint 只查改动的 + 上一遍报错的，
        其余照规则补跑或沿用，这一遍通过"""
        self.specs(self.wt, eslint={"failures": [["src/b.ts", "no-unused-vars"]]})
        res = self.accept(self.wt)
        self.assertTrue(res["verify_failed"])
        self.assertEqual(self.entry(res, "eslint src")["failed_files"], ["src/b.ts"])
        self.assertEqual(self.checks()[0]["commands"][1]["failed_files"], ["src/b.ts"])
        self.specs(self.wt)
        self.commit(self.wt, "fix a and b", {"src/a.ts": "export const a = 2\n", "src/b.ts": "export const b = 2\n"})
        mark = len(self.tool_calls())
        res = self.accept(self.wt)
        self.assertFalse(res["verify_failed"], res["verify"])
        self.assertEqual(self.modes(res), {"vitest run": "补跑", "eslint src": "补跑", "vite build": "沿用",
                                           "tsc --noEmit": "全量"})
        self.assertIn(("eslint", ["src/a.ts", "src/b.ts"]), self.calls_since(mark))
        self.assertIn("上一遍全量报错的", self.entry(res, "eslint src")["recheck"]["reason"])

    def test_eslint_failure_only_errored_files_recheck(self) -> None:
        """eslint 报错的文件之外改了 src/a.ts、报错的 src/b.ts 没动（规则配置之外修好的样子）：补跑仍带上 src/b.ts"""
        self.specs(self.wt, eslint={"failures": [["src/b.ts", "no-unused-vars"]]})
        self.accept(self.wt)
        self.specs(self.wt)
        self.commit(self.wt, "fix a", {"src/a.ts": "export const a = 2\n"})
        mark = len(self.tool_calls())
        res = self.accept(self.wt)
        self.assertEqual(self.calls_since(mark).count(("eslint", ["src/a.ts", "src/b.ts"])), 1)
        self.assertFalse(res["verify_failed"], res["verify"])

    def test_full_flag_runs_everything(self) -> None:
        """--full：这一遍全部照原样跑（dryer 也重跑），记成新的全量；--full 不带 --integration 是用法错误"""
        self.first()
        self.commit(self.wt, "fix a", {"src/a.ts": "export const a = 2\n"})
        mark = len(self.tool_calls())
        res = self.accept(self.wt, "--full")
        self.assertEqual(set(self.modes(res).values()), {"全量"})
        self.assertIn("--full", self.entry(res, "vitest run")["recheck"]["reason"])
        self.assertEqual(sorted(t for t, _ in self.calls_since(mark)), ["eslint", "tsc", "vite", "vitest"])
        self.assertEqual(self.dryer_calls(), 2)
        self.assertEqual({c["mode"] for c in self.checks()[-1]["commands"]}, {"全量"})
        bad = self.drover("accept", "--wt", str(self.wt), "--base", "HEAD", "--full", "--verify", "vitest run", rc=2)
        self.assertIn("--full 只给 --integration 用", bad.stderr)

    def test_vitest_new_failure_then_fixed(self) -> None:
        """--verify-baseline 的全量 vitest 第一遍有新失败（src/b.test.ts）；修好、又改了 src/a.ts：补跑 = related(改动的文件)
        加上那个失败的测试文件，这一遍通过"""
        failing = {"failures": [{"file": "src/b.test.ts", "test": "b > works"}]}
        self.specs(self.wt, vitest=failing)
        res = self.accept(self.wt, verify=(), baseline=("vitest run",), base="origin/main")
        entry = self.entry(res, "vitest run")
        self.assertFalse(entry["ok"])
        self.assertEqual(entry["baseline"]["new_failures"], ["src/b.test.ts > b > works"])
        self.assertEqual(entry["failed_files"], ["src/b.test.ts"])
        self.specs(self.wt)
        self.commit(self.wt, "fix", {"src/a.ts": "export const a = 2\n"})
        mark = len(self.tool_calls())
        res = self.accept(self.wt, verify=(), baseline=("vitest run",), base="origin/main")
        entry = self.entry(res, "vitest run")
        self.assertTrue(entry["ok"], entry)
        self.assertEqual(entry["recheck"]["mode"], "补跑")
        self.assertEqual(self.calls_since(mark), [("vitest", self.related(self.wt, "src/a.ts", "src/b.test.ts"))])
        self.assertEqual(self.checks()[-1]["commands"][0]["key"], "baseline vitest run")

    def test_incomplete_failure_list_runs_full(self) -> None:
        """上一遍全量没过、失败清单拿不全（输出认不出失败条目）：这一遍照原样全量跑"""
        self.specs(self.wt, vitest={"output": "boom: worker crashed\n", "exit": 1})
        res = self.accept(self.wt, verify=("vitest run",))
        self.assertNotIn("failed_files", self.entry(res, "vitest run"))
        self.specs(self.wt)
        self.commit(self.wt, "fix", {"src/a.ts": "export const a = 2\n"})
        mark = len(self.tool_calls())
        res = self.accept(self.wt, verify=("vitest run",))
        entry = self.entry(res, "vitest run")
        self.assertEqual(entry["recheck"]["mode"], "全量")
        self.assertIn("失败清单拿不全", entry["recheck"]["reason"])
        self.assertEqual(self.calls_since(mark), [("vitest", ["run"])])
        self.assertTrue(entry["ok"])

    def test_related_selects_nothing_reuses_full(self) -> None:
        """改的源文件没有测试导入（导入图里没有受影响的测试）：related 一个都没选中，沿用上一遍全量的结论、写明原因"""
        self.first()
        self.commit(self.wt, "touch c", {"src/c.ts": "export const c = 2\n"})
        mark = len(self.tool_calls())
        res = self.accept(self.wt)
        entry = self.entry(res, "vitest run")
        self.assertIn(("vitest", self.related(self.wt, "src/c.ts")), self.calls_since(mark))
        self.assertTrue(entry["ok"], entry)
        self.assertEqual(entry["recheck"]["mode"], "沿用")
        self.assertIn("导入图里没有受改动影响的测试", entry["recheck"]["reason"])
        self.assertFalse(res["verify_failed"])

    def test_deleted_source_runs_full(self) -> None:
        """删了一个源文件：每条照原样全量跑，原因列出删掉的文件"""
        self.first()
        self.git(self.wt, "rm", "-q", "src/c.ts")
        self.git(self.wt, "commit", "-q", "-m", "drop c")
        mark = len(self.tool_calls())
        res = self.accept(self.wt)
        self.assertEqual(set(self.modes(res).values()), {"全量"})
        self.assertIn("删除或改名了文件：src/c.ts", self.entry(res, "eslint src")["recheck"]["reason"])
        self.assertEqual(len(self.calls_since(mark)), 4)
        self.assertEqual(self.dryer_calls(), 2)

    def test_dirty_run_not_used_as_anchor(self) -> None:
        """有没提交的改动的一遍照原样全量跑、照记（clean false），之后不当补跑的依据：提交之后再跑按第一遍补跑"""
        self.first()
        first_tree = self.git(self.wt, "rev-parse", "HEAD^{tree}")
        self.write_files(self.wt, {"src/a.ts": "export const a = 2\n"})
        res = self.accept(self.wt)
        self.assertEqual(set(self.modes(res).values()), {"全量"})
        self.assertIn("有没提交的改动", self.entry(res, "vitest run")["recheck"]["reason"])
        self.assertFalse(self.checks()[-1]["clean"])
        self.assertFalse(res["integration_check"]["passed"])
        self.commit(self.wt, "fix a")
        res = self.accept(self.wt)
        vitest = self.entry(res, "vitest run")
        self.assertEqual(vitest["recheck"]["mode"], "补跑")
        self.assertEqual(vitest["recheck"]["anchor"]["tree"], first_tree)
        self.assertTrue(res["integration_check"]["passed"])


class TrialRecheckTests(RecheckCase, TrialCase):
    def test_trial_full_run_shared_with_integration(self) -> None:
        """试集成上全量跑过，正式集成后树相同：集成 worktree 上一条都不跑（全部沿用、dryer 也沿用），依据是试集成那一遍"""
        twt = self.hand_trial(self.a)
        self.specs(twt)
        res = self.accept(twt, save="accept-trial-shop.json")
        self.assertEqual(set(self.modes(res).values()), {"全量"})
        self.assertEqual(self.checks()[0]["where"], "trial")
        iwt = Path(self.integrate(self.a)["worktree_path"])
        self.specs(iwt)
        mark = len(self.tool_calls())
        res = self.accept(iwt)
        self.assertEqual(set(self.modes(res).values()), {"沿用"}, res["verify"])
        self.assertEqual(self.entry(res, "vitest run")["recheck"]["reason"], "和上一遍全量检查的是同一棵树")
        self.assertEqual(self.calls_since(mark), [])
        self.assertEqual(self.dryer_calls(), 1)
        anchor = self.entry(res, "vitest run")["recheck"]["anchor"]
        self.assertEqual((anchor["saved_to"], anchor["head"]), (str(self.state / self.SLUG / "accept-trial-shop.json"), None))
        self.assertTrue(res["integration_check"]["passed"])


if __name__ == "__main__":
    unittest.main()
