#!/usr/bin/env python3
"""drover update 的 release 通道（发布包）的测试（标准库 unittest）：python3 tests/test_update_release.py

release 通道不碰 git：查最新版、下包都经跑着的这份包里的入口脚本（sh <包目录>/install.sh --print-latest /
--fetch --version <版本>），装是跑新包的 install.py --json --mode release。入口脚本的这两个跑法和 install.py 的 release 模式
归别的条目，这里用假的（照接口初稿），所以这份测试证明的是"按接口调对了、结果记对了"，不是三条接起来能用：
- 假发布源：本地目录 site/（DROVER_RELEASE_BASE 指它）。site/VERSION 是发布页上的 VERSION，site/<版本>/ 是那一版解开的包；
  site/unreachable（连不上）、site/fetch-unreachable（查得到、下不了）、site/<版本>.bad（校验值不对）、
  site/<版本>.elsewhere（入口给了别的目录）是造失败用的标记。
- 假入口脚本 FAKE_ENTRY（sh）：退出码照初稿（0 成功、2 参数错、3 还没有 VERSION、4 连不上或下载失败、5 校验值不对、
  6 解包失败），标准错误最后一行是给人看的原因；--fetch 把 site/<版本>/ 复制到 <状态目录>/releases/<版本>，已经有就直接用，
  标准输出最后一行是这个目录。每次调用记进 entry-calls.log（参数、DROVER_FETCH_TRIES、DROVER_FETCH_MAX_TIME）。
- 假 install.py FAKE_INSTALL：把 <状态目录>/pkg 原子地指向自己所在的包目录、建入口软链、写安装记录（mode release、
  installed_commit 是 RELEASE.json 的 commit）；--check --json 报装好了；<状态目录>/fake-install-fail 写 before / after 让它在
  换指向之前 / 之后失败，写 noswitch 让它报成功却不换指向。每次调用记进 install-calls.log。
- 假包目录：本 worktree 的 bin/drover + 假入口 + 假 install.py + RELEASE.json + flow/dispatch.md。
update 经入口软链 <状态目录>/bin/drover → pkg/bin/drover 在子进程里跑（后台的自动更新也是经入口起的）。临时 HOME、临时
DROVER_STATE_DIR，绝不碰真实 HOME，不联网。
老用户过渡（机器还是 git 形态、通道是 release）的用例在最后一节（GitInstallTestBase）：照 tests/test_update.py 的办法建临时
远端和 clone，用真 install.py 按 link 装；包里的 install.py 还是假的。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_install import PKG, InstallTestBase  # noqa: E402
from test_update import CLONE_INSTALL_DOC, INSTALL_CMD, UpdateTestBase, dump  # noqa: E402

FAKE_ENTRY = r'''#!/bin/sh
# 假入口脚本（测试用），照接口初稿：--print-latest / --fetch --version <版本>。
base="$DROVER_RELEASE_BASE"
state="${DROVER_STATE_DIR:-$HOME/.drover}"
echo "$* tries=${DROVER_FETCH_TRIES:-} max=${DROVER_FETCH_MAX_TIME:-}" >> "$FAKE_ENTRY_LOG"
if [ -f "$base/unreachable" ]; then
    echo "curl: (7) Failed to connect to release host" >&2
    echo "连不上 $base" >&2
    exit 4
fi
case "$1" in
--print-latest)
    if [ ! -f "$base/VERSION" ]; then
        echo "发布页上还没有 VERSION" >&2
        exit 3
    fi
    echo "查 $base/VERSION" >&2
    cat "$base/VERSION"
    ;;
--fetch)
    version="$3"
    if [ -f "$base/fetch-unreachable" ] || [ ! -d "$base/$version" ]; then
        echo "下载 $version 的包失败" >&2
        exit 4
    fi
    if [ -f "$base/$version.bad" ]; then
        echo "$version 的包校验值不对" >&2
        exit 5
    fi
    dest="$state/releases/$version"
    if [ ! -d "$dest" ]; then
        mkdir -p "$state/releases" || exit 1
        cp -R "$base/$version" "$dest" || exit 6
    fi
    echo "下载并解开了 $version"
    if [ -f "$base/$version.elsewhere" ]; then
        cat "$base/$version.elsewhere"
    else
        echo "$dest"
    fi
    ;;
*)
    echo "不认识的参数：$*" >&2
    exit 2
    ;;
esac
'''

FAKE_INSTALL = r'''#!/usr/bin/env python3
"""假 install.py（测试用），照新包 install 的接口：--json --mode release --host …、--check --json。"""
import json
import os
import shutil
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
state_dir = Path(os.environ.get("DROVER_STATE_DIR") or Path.home() / ".drover")
args = sys.argv[1:]
with open(os.environ["FAKE_INSTALL_LOG"], "a") as f:
    f.write(json.dumps({"root": str(root), "args": args}) + "\n")
if "--check" in args:
    print(json.dumps({"ok": True, "steps": [], "verdicts": [], "deps": []}))
    sys.exit(0)
steps = []


def finish(ok):
    print(json.dumps({"ok": ok, "steps": steps, "notes": []}))
    sys.exit(0 if ok else 1)


fail = state_dir / "fake-install-fail"
when = fail.read_text().strip() if fail.exists() else ""
if when == "before":
    steps.append({"key": "pkg", "label": "包目录", "changes": [], "result": "失败：测试让它在换指向之前失败"})
    finish(False)
if when == "noswitch":
    finish(True)
pkg = state_dir / "pkg"
changed = os.path.realpath(pkg) != str(root)
if changed:
    if pkg.is_dir() and not pkg.is_symlink():  # copy 模式的旧副本：挪走（假的，不讲究原子）
        shutil.rmtree(pkg)
    tmp = state_dir / "pkg.new"
    if tmp.is_symlink():
        tmp.unlink()
    tmp.symlink_to(root)
    os.replace(tmp, pkg)
entry = state_dir / "bin" / "drover"
if not entry.is_symlink():
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.symlink_to(pkg / "bin" / "drover")
steps.append({"key": "pkg", "label": "包目录", "changes": ["换指向"] if changed else [],
              "result": "完成" if changed else "已是最新"})
if when == "after":
    steps.append({"key": "routing", "label": "路由规则", "changes": [], "result": "失败：测试让它在换指向之后失败"})
    finish(False)
release = json.loads((root / "RELEASE.json").read_text())
host = args[args.index("--host") + 1] if "--host" in args else "claude"
record = {"mode": "release", "source": str(root), "hosts": ["claude", "codex"] if host == "both" else [host],
          "installed_commit": release["commit"]}
state_file = state_dir / "drover-install.json"
if not state_file.exists() or json.loads(state_file.read_text()) != record:
    state_file.write_text(json.dumps(record))
finish(True)
'''


def commit_of(version: str) -> str:
    """假发布源里 version 这一版的提交（40 位十六进制，按版本号定死）。"""
    return hashlib.sha1(version.encode()).hexdigest()


class ReleaseSite:
    """假发布源、假包和看结果的工具，混进 InstallTestBase 的子类里用（要 self.tmp、self.env、self.state_home、self.pkg_dir）。"""

    update = UpdateTestBase.update
    update_json = UpdateTestBase.update_json
    load_cli = UpdateTestBase.load_cli

    def site_setup(self) -> None:
        self.site = self.tmp / "site"
        self.site.mkdir()
        self.history: list = []
        self.releases = self.state_home / "releases"
        self.record_file = self.state_home / "auto-update.json"
        self.entry_log = self.tmp / "entry-calls.log"
        self.install_log = self.tmp / "install-calls.log"
        for name in ("DROVER_AUTO_UPDATE", "DROVER_FETCH_TRIES", "DROVER_FETCH_MAX_TIME"):
            self.env.pop(name, None)
        self.env.update(DROVER_STATE_DIR=str(self.state_home), DROVER_RELEASE_BASE=str(self.site),
                        FAKE_ENTRY_LOG=str(self.entry_log), FAKE_INSTALL_LOG=str(self.install_log))

    def publish(self, version: str, titles: tuple = (), dispatch: str = "流程第 1 版\n", latest: bool = True,
                commit: str = None) -> str:
        """作者发一版：site/<版本>/ 是解开的包（RELEASE.json 的 history 是到这一版为止发过的全部版本，新的在前），latest 时
        发布页的 VERSION 指向它（三行：version、commit、herdr）。返回这一版的提交：commit 不给按版本号定死，给了用它
        （git 形态的用例要它等于 clone 的 HEAD）。"""
        commit = commit or commit_of(version)
        self.history.insert(0, {"version": version, "commit": commit, "titles": list(titles)})
        root = self.site / version
        (root / "bin").mkdir(parents=True)
        (root / "flow").mkdir()
        shutil.copy2(PKG / "bin" / "drover", root / "bin" / "drover")
        (root / "install.sh").write_text(FAKE_ENTRY)
        (root / "install.py").write_text(FAKE_INSTALL)
        (root / "flow" / "dispatch.md").write_text(dispatch)
        (root / "README.md").write_text("假包，每一版都一样\n")
        (root / "RELEASE.json").write_text(json.dumps(
            {"schema": 1, "version": version, "commit": commit, "history": self.history}, ensure_ascii=False))
        if latest:
            self.set_latest(f"version={version}\ncommit={commit}\nherdr=0.9.5\n")
        return commit

    def set_latest(self, text: str) -> None:
        (self.site / "VERSION").write_text(text)

    def install_package(self, version: str) -> None:
        """照一条 curl 命令装好的样子：包解在 <状态目录>/releases/<版本>，跑它的 install.py（pkg、入口软链、安装记录）。"""
        dest = self.releases / version
        shutil.copytree(self.site / version, dest, symlinks=True)
        p = subprocess.run([sys.executable, str(dest / "install.py"), "--json", "--mode", "release", "--host", "claude"],
                           env=self.env, cwd=str(self.tmp), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.install_log.unlink()

    def record(self) -> dict:
        return json.loads(self.record_file.read_text()) if self.record_file.exists() else {}

    def entry_calls(self) -> list:
        return self.entry_log.read_text().splitlines() if self.entry_log.exists() else []

    def installs(self) -> list:
        """假 install.py 被调了哪几次（不算 --check）：[(包目录名, 参数)]。"""
        calls = [json.loads(line) for line in self.install_log.read_text().splitlines()] if self.install_log.exists() else []
        return [(Path(c["root"]).name, c["args"]) for c in calls if "--check" not in c["args"]]

    def installed(self) -> str:
        """<状态目录>/pkg 现在指向哪一版的目录（目录名）。"""
        return Path(os.path.realpath(self.pkg_dir)).name

    def on_disk(self) -> list:
        return sorted(p.name for p in self.releases.iterdir()) if self.releases.is_dir() else []

    def untouched(self) -> tuple:
        """更新会动的东西：pkg 的指向、releases 下有哪些目录、安装记录的改动时间、install 跑了几次。"""
        state = self.state_home / "drover-install.json"
        return self.installed(), self.on_disk(), state.stat().st_mtime_ns, len(self.installs())


class ReleaseTestBase(ReleaseSite, InstallTestBase):
    """机器已经是包形态：装着 v0.1.0（releases/v0.1.0，pkg 指向它），config.json 没写 update_channel（默认 release）。"""

    def setUp(self) -> None:
        super().setUp()
        self.site_setup()
        self.v1 = self.publish("v0.1.0", ("第一版",))
        self.install_package("v0.1.0")

    def publish_v2(self) -> str:
        return self.publish("v0.2.0", ("dispatch：改流程", "readme：第 2 条"), dispatch="流程第 2 版\n")


# ---------------------------------------------------------------- 有新版本：装上、记录


class ReleaseUpdateTests(ReleaseTestBase):
    def test_auto_installs_new_version_and_records(self) -> None:
        """--auto 有新版本：查最新版、下包（无人值守：每个文件只下 1 次、限 300 秒）、跑新包的 install.py --json --mode release
        （宿主按安装记录），pkg 换成新版本；auto-update.json：result updated，update 的 from / to 是两个提交、from_tag / to_tag
        是版本号、count / titles 取新包 history 里比旧版本新的那几项、flow_changed 按新旧两个包目录比；日志写版本号；
        watch --main 报 updated(v0.1.0..v0.2.0)。再跑一次：已是最新，不下包、不跑 install"""
        v2 = self.publish_v2()
        started = time.time()
        p = self.update("--auto")
        lines = p.stdout.splitlines()
        self.assertRegex(lines[0], r"^\[\d\d-\d\d \d\d:\d\d:\d\d\] drover update --auto：updated$")
        self.assertEqual(lines[1:4], ["drover 已更新：v0.1.0→v0.2.0（2 个新提交）", "  · dispatch：改流程", "  · readme：第 2 条"])
        self.assertEqual(self.installed(), "v0.2.0")
        self.assertEqual(self.entry_calls(), ["--print-latest tries=1 max=300", "--fetch --version v0.2.0 tries=1 max=300"])
        self.assertEqual(self.installs(), [("v0.2.0", ["--json", "--mode", "release", "--host", "claude"])])
        rec = self.record()
        self.assertEqual(rec["result"], "updated")
        self.assertGreaterEqual(rec["last_attempt"], started - 1)
        self.assertNotIn("error", rec)
        upd = rec["update"]
        self.assertEqual({k: v for k, v in upd.items() if k != "at"},
                         {"from": self.v1, "to": v2, "from_tag": "v0.1.0", "to_tag": "v0.2.0", "count": 2,
                          "titles": ["dispatch：改流程", "readme：第 2 条"], "routing_changed": False,
                          "flow_changed": True, "announced": False, "source": "auto"})
        d = self.load_cli(self.pkg_dir / "bin" / "drover")
        self.assertEqual(d.drover_main_events(time.time()), ["updated(v0.1.0..v0.2.0)"])

        p = self.update("--auto")
        self.assertIn("up_to_date（v0.2.0，没有要装的新版本，没重跑 install）", p.stdout.splitlines()[0])
        self.assertEqual(self.entry_calls()[2:], ["--print-latest tries=1 max=300"])
        self.assertEqual(len(self.installs()), 1)
        self.assertEqual(self.record()["result"], "up_to_date")

    def test_manual_update_records(self) -> None:
        """手动 drover update 有新版本：每个文件最多下 3 次；--json 的 before / after / status / new_commits / changed_files
        （新包里有、旧目录里没有或内容不同的）；换了装着的版本就记 update（source manual、announced true），看板第二行两头写
        版本号。隔了一版（v0.2.0 没装过直接到 v0.3.0）：标题是这两版的，新的在前"""
        v2 = self.publish_v2()
        out = self.update_json()
        self.assertTrue(out["ok"], dump(out))
        self.assertEqual((out["channel"], out["mode"], out["hosts"], out["clone"]), ("release", "release", ["claude"], None))
        self.assertEqual((out["before"], out["after"], out["release"], out["from_tag"], out["to_tag"]),
                         (self.v1, v2, "v0.2.0", "v0.1.0", "v0.2.0"))
        self.assertEqual(out["new_commits"], {"count": 2, "titles": ["dispatch：改流程", "readme：第 2 条"]})
        self.assertEqual(out["changed_files"], ["RELEASE.json", "flow/dispatch.md"])
        self.assertTrue(out["check"]["ok"], dump(out))
        self.assertTrue(any("flow" in s or "流程" in s for s in out["next_steps"]), out["next_steps"])
        self.assertEqual(self.entry_calls(), ["--print-latest tries=3 max=300", "--fetch --version v0.2.0 tries=3 max=300"])
        upd = self.record()["update"]
        self.assertEqual((upd["from"], upd["to"], upd["from_tag"], upd["to_tag"], upd["count"], upd["flow_changed"],
                          upd["announced"], upd["source"]), (self.v1, v2, "v0.1.0", "v0.2.0", 2, True, True, "manual"))
        d = self.load_cli(self.pkg_dir / "bin" / "drover")
        stamp = time.strftime("%m-%d %H:%M", time.localtime(upd["at"]))
        self.assertEqual(d.drover_board(time.time())[1], [f"drover 已更新 v0.1.0→v0.2.0（{stamp}，手动）"])

        self.publish("v0.3.0", ("第 3 版的一条",), latest=False)
        v4 = self.publish("v0.4.0", ("第 4 版的一条", "第 4 版的另一条"))
        lines = self.update().stdout.splitlines()
        self.assertEqual(lines[:4], ["drover 已更新：v0.2.0→v0.4.0（3 个新提交）", "  · 第 4 版的一条", "  · 第 4 版的另一条",
                                     "  · 第 3 版的一条"])
        self.assertEqual((self.installed(), self.record()["update"]["to"]), ("v0.4.0", v4))

    def test_release_base_from_config(self) -> None:
        """环境变量没设 DROVER_RELEASE_BASE、config.json 写了 release_base：放进入口脚本的环境（入口脚本不读 config.json）"""
        self.publish_v2()
        self.write_json(self.config, {"release_base": self.env.pop("DROVER_RELEASE_BASE")})
        self.update()
        self.assertEqual(self.installed(), "v0.2.0")

    def test_version_file_unknown_keys_are_skipped(self) -> None:
        """发布页的 VERSION 除了 version、commit 还有别的行（herdr=<钉的 herdr 版本>，以后可能再加）：只取认识的键，不认识的键、
        空行、没有等号的行都跳过，不算格式不对；行的先后不要紧"""
        v2 = self.publish_v2()
        self.set_latest(f"herdr=0.9.5\n\nversion=v0.2.0\nfuture_key=a=b\n# 以后加的说明\ncommit={v2}\n")
        out = self.update_json("--dry-run")
        self.assertEqual((out["ok"], out["status"], out["release"], out["target_sha"]), (True, "behind", "v0.2.0", v2))
        self.update()
        self.assertEqual(self.installed(), "v0.2.0")


# ---------------------------------------------------------------- 没有要装的


class ReleaseUpToDateTests(ReleaseTestBase):
    def test_up_to_date(self) -> None:
        """最新的就是装着的：--auto 记 up_to_date，不下包、不跑 install，没有 update 记录；手动照旧重跑装着那一版的 install
        （装对的项跳过），退出码 0，不写记录"""
        before = self.untouched()
        p = self.update("--auto")
        self.assertIn("up_to_date（v0.1.0，没有要装的新版本，没重跑 install）", p.stdout.splitlines()[0])
        self.assertEqual((self.record()["result"], "update" in self.record()), ("up_to_date", False))
        self.assertEqual(self.entry_calls(), ["--print-latest tries=1 max=300"])
        self.assertEqual(self.untouched(), before)

        lines = self.update().stdout.splitlines()
        self.assertEqual(lines[0], "drover 已是最新（v0.1.0）")
        self.assertIn("安装：都已是最新", lines)
        self.assertEqual(lines[-1], "下一步：不用做别的")
        self.assertEqual(self.installs(), [("v0.1.0", ["--json", "--mode", "release", "--host", "claude"])])
        self.assertEqual((self.installed(), self.on_disk(), "update" in self.record()), ("v0.1.0", ["v0.1.0"], False))

    def test_older_latest_is_not_rolled_back(self) -> None:
        """发布页上最新的比装着的旧：不回退、不下包；--auto 记 up_to_date，手动说一句不回退、退出码 0"""
        self.publish_v2()
        self.update()
        self.set_latest(f"version=v0.1.0\ncommit={self.v1}\n")
        calls = len(self.entry_calls())
        p = self.update("--auto")
        self.assertIn("up_to_date（v0.2.0，", p.stdout.splitlines()[0])
        self.assertEqual(self.update().stdout.splitlines()[0], "drover 已是最新（v0.2.0）；装着的比最新发布的版本 v0.1.0 新，不回退")
        self.assertEqual(self.installed(), "v0.2.0")
        self.assertEqual(self.entry_calls()[calls:], ["--print-latest tries=1 max=300", "--print-latest tries=3 max=300"])

    def test_dry_run_only_reads_version(self) -> None:
        """--dry-run：只查发布页的 VERSION，报当前版本、最新版本、去掉 --dry-run 会怎样；不下载、不跑 install、不写文件、
        不拿 update 的锁（状态目录里什么都没多）"""
        files = sorted(str(p.relative_to(self.state_home)) for p in self.state_home.rglob("*"))
        before = self.untouched()
        out = self.update_json("--dry-run")
        self.assertTrue(out["ok"], dump(out))
        self.assertEqual((out["dry_run"], out["channel"], out["status"], out["before"], out["release"]),
                         (True, "release", "up_to_date", self.v1, "v0.1.0"))
        self.assertNotIn("install", out)
        v2 = self.publish_v2()
        out = self.update_json("--dry-run")
        self.assertEqual((out["ok"], out["status"], out["release"], out["target_sha"]), (True, "behind", "v0.2.0", v2))
        text = self.update("--dry-run").stdout
        self.assertIn("没下载、没跑 install、没写文件", text.splitlines()[0])
        self.assertIn("当前 v0.1.0，", text)
        self.assertIn("去掉 --dry-run 会下载 v0.2.0 并安装", text)
        self.assertEqual(self.entry_calls(), ["--print-latest tries=3 max=300"] * 3)
        self.assertEqual(self.untouched(), before)
        self.assertEqual(sorted(str(p.relative_to(self.state_home)) for p in self.state_home.rglob("*")), files)


# ---------------------------------------------------------------- 装不了：什么都没换


class ReleaseBlockedTests(ReleaseTestBase):
    def test_no_release_on_page(self) -> None:
        """发布页上还没有 VERSION（入口退出码 3）：不下包、不跑 install，说清楚还没有发布的版本；--auto 记 blocked / no_release"""
        (self.site / "VERSION").unlink()
        before = self.untouched()
        out = self.update_json(rc=1)
        self.assertEqual((out["status"], out["release"], out["channel"]), ("no_release", None, "release"))
        self.assertIn("还没有发布的版本", out["error"])
        self.assertNotIn("install", out)
        first = self.update(rc=1).stdout.splitlines()[0]
        self.assertTrue(first.startswith("drover 没更新（没换版本、没重跑 install）："), first)
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual((rec["result"], rec["blocked_status"]), ("blocked", "no_release"))
        self.assertIn("还没有发布的版本", rec["error"])
        self.assertEqual(self.untouched(), before)
        self.assertNotIn("--fetch", " ".join(self.entry_calls()))

    def test_unreachable_changes_nothing(self) -> None:
        """连不上发布页（入口退出码 4）：result unreachable、unreachable_since、error 说连不上并带上入口脚本给的原因；什么都没换。
        再连不上一次 unreachable_since 不变；查得到最新版、下包时连不上也算连不上；连上了就清掉"""
        self.publish_v2()
        (self.site / "unreachable").write_text("")
        before = self.untouched()
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual(rec["result"], "unreachable")
        self.assertIn("连不上发布页", rec["error"])
        self.assertIn(f"连不上 {self.site}", rec["error"])
        since = rec["unreachable_since"]
        self.assertTrue(self.update(rc=1).stdout.startswith("drover 没更新：查最新版本失败：连不上发布页"))

        (self.site / "unreachable").unlink()
        (self.site / "fetch-unreachable").write_text("")
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual((rec["result"], rec["unreachable_since"]), ("unreachable", since))
        self.assertIn("下载 v0.2.0 的包失败", rec["error"])
        self.assertEqual(self.untouched(), before)

        (self.site / "fetch-unreachable").unlink()
        self.update("--auto")
        self.assertEqual((self.record()["result"], "unreachable_since" in self.record()), ("updated", False))

    def test_checksum_mismatch_changes_nothing(self) -> None:
        """包的校验值不对（入口退出码 5）：没装、什么都没换（pkg 还指着旧版本，releases 下没多目录，没跑 install）；
        --auto 记 failed，error 带入口脚本给的原因"""
        self.publish_v2()
        (self.site / "v0.2.0.bad").write_text("")
        before = self.untouched()
        p = self.update(rc=1)
        self.assertTrue(p.stdout.startswith("drover 没更新：下载 v0.2.0 失败（入口脚本退出码 5）"), p.stdout)
        self.assertIn("v0.2.0 的包校验值不对", p.stdout)
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual(rec["result"], "failed")
        self.assertIn("校验值不对", rec["error"])
        self.assertNotIn("update", rec)
        self.assertEqual(self.untouched(), before)

    def test_release_page_data_checked_before_use(self) -> None:
        """来自发布页的东西先检查再用：VERSION 里的版本号不是 vX.Y.Z、提交不是 40 位十六进制 → 不拿去下包；入口给的目录不在
        <状态目录>/releases/<版本>、包里 RELEASE.json 的提交和 VERSION 对不上 → 不跑它的 install.py。都记 failed"""
        v2 = self.publish_v2()
        before = self.untouched()
        for text in (f"version=v0.2.0/../../x\ncommit={v2}\n", "version=v0.2.0\ncommit=abc123\n", "<html>404</html>\n"):
            self.set_latest(text)
            self.assertIn("VERSION", self.update(rc=1).stdout)
        self.assertNotIn("--fetch", " ".join(self.entry_calls()))

        self.set_latest(f"version=v0.2.0\ncommit={v2}\n")
        elsewhere = self.tmp / "elsewhere"
        shutil.copytree(self.site / "v0.2.0", elsewhere)
        (self.site / "v0.2.0.elsewhere").write_text(f"{elsewhere}\n")
        self.assertIn("目录不对", self.update(rc=1).stdout)
        (self.site / "v0.2.0.elsewhere").unlink()
        self.set_latest(f"version=v0.2.0\ncommit={'0' * 40}\n")
        self.assertIn("和发布页对不上", self.update(rc=1).stdout)
        self.update("--auto", rc=1)
        self.assertEqual(self.record()["result"], "failed")
        self.assertEqual((self.installed(), len(self.installs())), (before[0], before[3]))

    def test_main_channel_on_package_install_is_an_error(self) -> None:
        """包形态的机器在 config.json 里写了 update_channel: main：报错说清楚这台是发布包装的、没有 git clone，两个办法
        （改回 release；git clone 再装）；不查发布页、不跑 install；--auto 记 failed"""
        self.publish_v2()
        self.write_json(self.config, {"update_channel": "main"})
        before = self.untouched()
        p = self.update(rc=1)
        self.assertTrue(p.stdout.startswith('drover 没更新：~/.drover/config.json 里写了 "update_channel": "main"'), p.stdout)
        for word in ("发布包", "git clone", '"release"', f"照 ~/.drover/pkg/{CLONE_INSTALL_DOC}"):
            self.assertIn(word, p.stdout)
        for gone in ("./install.sh", "README"):
            self.assertNotIn(gone, p.stdout)
        self.update("--dry-run", rc=1)
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual(rec["result"], "failed")
        self.assertIn("update_channel", rec["error"])
        self.assertEqual((self.untouched(), self.entry_calls()), (before, []))


# ---------------------------------------------------------------- install 没装好、只留两版


class ReleaseInstallTests(ReleaseTestBase):
    def test_install_failure_retried_until_fixed(self) -> None:
        """新包的 install 没装好：在换指向之前失败 → 装着的还是旧版本，不记 update，result install_failed、error 写失败项；
        换了指向之后失败 → 记 update 但不报（watch --main 等装好）；之后每次检查重跑新包的 install（包已经下好，不重下），
        装好那次 result 是 updated / up_to_date、error 清掉，update 的提交数不重复算"""
        v2 = self.publish_v2()
        fail = self.state_home / "fake-install-fail"
        fail.write_text("before")
        p = self.update("--auto", rc=1)
        self.assertIn("drover 没换成 v0.2.0（还是 v0.1.0）", p.stdout.splitlines())
        rec = self.record()
        self.assertEqual((rec["result"], "update" in rec, self.installed()), ("install_failed", False, "v0.1.0"))
        self.assertIn("换指向之前失败", rec["error"])

        fail.write_text("after")
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual((rec["result"], rec["update"]["to"], rec["update"]["count"], self.installed()),
                         ("install_failed", v2, 2, "v0.2.0"))
        d = self.load_cli(self.pkg_dir / "bin" / "drover")
        events: list = []
        d.drover_take_events(self.record(), time.time(), events)
        self.assertEqual(events, ["update-blocked"])

        fail.unlink()
        p = self.update("--auto")
        self.assertIn("上次没装好，重跑了 install", p.stdout)
        rec = self.record()
        self.assertEqual((rec["result"], rec["update"]["from"], rec["update"]["to"], rec["update"]["count"]),
                         ("up_to_date", self.v1, v2, 2))
        self.assertNotIn("error", rec)
        self.assertEqual([name for name, _ in self.installs()], ["v0.2.0"] * 3)
        self.assertEqual(d.drover_main_events(time.time()), ["updated(v0.1.0..v0.2.0)"])

    def test_keeps_two_versions(self) -> None:
        """只留两版：装好新版本之后，releases 下只留新版本和上一版（正在跑的进程还从上一版的目录读文件），更早的、
        下好没用上的都删掉；没换版本的那次（已是最新，重跑 install）不删"""
        (self.releases / "v0.0.9").mkdir()
        (self.releases / "v0.0.9" / "README.md").write_text("下好没用上的一版\n")
        self.publish_v2()
        out = self.update_json()
        self.assertEqual((self.on_disk(), out["removed_releases"]), (["v0.1.0", "v0.2.0"], ["v0.0.9"]))
        self.publish("v0.3.0", ("第 3 版的一条",))
        self.update("--auto")
        self.assertEqual((self.on_disk(), self.installed()), (["v0.2.0", "v0.3.0"], "v0.3.0"))
        self.update()
        self.assertEqual(self.on_disk(), ["v0.2.0", "v0.3.0"])

    def test_prune_skips_dot_directories(self) -> None:
        """清理旧版本目录时不碰名字以点开头的目录：入口脚本解包用的临时目录 releases/.incoming-<版本>.<进程号> 也在这里，
        更新收尾时别的安装命令可能正解到一半，删了它那次安装拿到的就是不完整的目录。旧版本照删"""
        (self.releases / "v0.0.9").mkdir()
        unpacking = self.releases / ".incoming-v0.3.0.4242" / "drover-v0.3.0"
        unpacking.mkdir(parents=True)
        (unpacking / "RELEASE.json").write_text("{}")
        self.publish_v2()
        out = self.update_json()
        self.assertEqual((self.on_disk(), out["removed_releases"]),
                         ([".incoming-v0.3.0.4242", "v0.1.0", "v0.2.0"], ["v0.0.9"]))
        self.assertTrue((unpacking / "RELEASE.json").is_file())

    def test_install_ok_without_switching_is_failed(self) -> None:
        """新包的 install 报成功、pkg 却没换过去：不记成已是最新——--auto 记 failed，原因写明 install 报成功但没换到新版本；
        手动退出码 1；没有 update 记录，下好的版本目录和旧版本目录都留着。install 正常了再跑就装上、error 清掉"""
        v2 = self.publish_v2()
        fail = self.state_home / "fake-install-fail"
        fail.write_text("noswitch")
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual((rec["result"], "update" in rec, self.installed()), ("failed", False, "v0.1.0"))
        self.assertIn("install 报成功但没换到新版本", rec["error"])
        p = self.update(rc=1)
        self.assertTrue(p.stdout.startswith("drover 没更新："), p.stdout)
        self.assertIn("install 报成功但没换到新版本", p.stdout)
        self.assertIn(f"还是这样就重跑一遍安装命令（{INSTALL_CMD} --host claude）", p.stdout)
        self.assertNotIn("README", p.stdout)
        self.assertEqual((self.on_disk(), "update" in self.record()), (["v0.1.0", "v0.2.0"], False))

        fail.unlink()
        self.update("--auto")
        rec = self.record()
        self.assertEqual((rec["result"], rec["update"]["to"], self.installed()), ("updated", v2, "v0.2.0"))
        self.assertNotIn("error", rec)


# ---------------------------------------------------------------- 老用户过渡：git clone 换成发布包


class GitInstallTestBase(ReleaseSite, UpdateTestBase):
    """机器还是 git 形态（老用户）：照 README 从 clone 按 link 装的（pkg 软链指向 clone ~/.drover/src），config.json 没写
    update_channel（默认 release）。git 形态跑的是 clone 里的入口脚本：远端里的 install.sh 先换成假入口并提交，clone 拉下来
    （这样 clone 是干净的）。包里的 install.py 还是假的：把 pkg 换到包目录，不动 clone。head0 是装好时 clone 的 HEAD。"""
    channel = None
    install_args: tuple = ("--host", "claude")

    def setUp(self) -> None:
        super().setUp()
        self.site_setup()
        (self.dev / "install.sh").write_text(FAKE_ENTRY)
        self.git(self.dev, "commit", "-q", "-am", "install.sh 换成假入口（测试）")
        self.git(self.dev, "push", "-q", "origin", "HEAD:main")
        self.git(self.clone, "pull", "-q", "--ff-only")
        self.clone_install(*self.install_args)
        self.head0 = self.head(self.clone)

    def clone_state(self) -> tuple:
        """clone 现在的样子：HEAD、已跟踪文件的改动（git status）。换成包、被挡住都不动它。"""
        return self.head(self.clone), self.git(self.clone, "status", "--porcelain", "--untracked-files=no")


class GitToPackageTests(GitInstallTestBase):
    def test_same_version_switches_to_package(self) -> None:
        """老用户过渡的第二步：clone 已经在最新发布的版本上（旧代码快进到的）。--dry-run 说装着的是 git clone、会下载这一版，
        什么都不动。--auto：下这一版的包、跑包里的 install.py --json --mode release（宿主按安装记录），pkg 从 clone 换到
        releases/<版本>；版本没变：result up_to_date、不写 update 记录，第一行接一句安装换成了发布包、原来的 clone 没删，
        不说"上次没装好"；clone 原样。再查一次：已是包形态、已是最新，不下包、不跑 install"""
        self.publish("v0.3.0", ("更早的一版",), latest=False)
        self.publish("v0.4.0", ("第 4 版的一条",), commit=self.head0)
        out = self.update_json("--dry-run")
        self.assertEqual((out["ok"], out["status"], out["channel"], out["mode"], out["release"], out["clone"]),
                         (True, "to_package", "release", "link", "v0.4.0", os.path.realpath(self.clone)))
        dry = self.update("--dry-run").stdout
        self.assertIn("装着的：git clone ~/.drover/src（link 模式）", dry)
        self.assertIn("去掉 --dry-run 会下载 v0.4.0", dry)
        self.assertEqual((self.installed(), self.on_disk(), self.installs()), ("src", [], []))

        lines = self.update("--auto").stdout.splitlines()
        self.assertRegex(lines[0], r"drover update --auto：up_to_date$")
        self.assertEqual(lines[1], "drover 已是最新（v0.4.0）；安装换成了发布包（~/.drover/releases/v0.4.0），"
                                   "原来的 clone ~/.drover/src 不再使用、没删")
        self.assertEqual(self.entry_calls()[2:], ["--print-latest tries=1 max=300", "--fetch --version v0.4.0 tries=1 max=300"])
        self.assertEqual(self.installs(), [("v0.4.0", ["--json", "--mode", "release", "--host", "claude"])])
        self.assertEqual((self.installed(), self.on_disk()), ("v0.4.0", ["v0.4.0"]))
        self.assertEqual(self.clone_state(), (self.head0, ""))
        rec = self.record()
        self.assertEqual((rec["result"], "update" in rec, "error" in rec), ("up_to_date", False, False))

        p = self.update("--auto")
        self.assertIn("up_to_date（v0.4.0，没有要装的新版本，没重跑 install）", p.stdout.splitlines()[0])
        self.assertEqual((len(self.installs()), self.installed()), (1, "v0.4.0"))

    def test_older_release_switches_and_updates(self) -> None:
        """clone 停在上一个发布的版本上、发布页有更新的：手动 drover update 一步换成新版本的包。第一行说已更新（两头的版本号、
        更新了什么取新包的清单）、接一句安装换成了发布包；记 update（from 是 clone 的 HEAD、to 是新版本的提交，manual）；
        clone 原样"""
        self.publish("v0.4.0", ("第 4 版的一条",), commit=self.head0, latest=False)
        v5 = self.publish("v0.5.0", ("第 5 版的一条", "第 5 版的另一条"))
        lines = self.update().stdout.splitlines()
        self.assertEqual(lines[:3], ["drover 已更新：v0.4.0→v0.5.0（2 个新提交）；安装换成了发布包（~/.drover/releases/v0.5.0），"
                                     "原来的 clone ~/.drover/src 不再使用、没删", "  · 第 5 版的一条", "  · 第 5 版的另一条"])
        self.assertEqual(self.installs(), [("v0.5.0", ["--json", "--mode", "release", "--host", "claude"])])
        self.assertEqual((self.installed(), self.on_disk(), self.clone_state()), ("v0.5.0", ["v0.5.0"], (self.head0, "")))
        upd = self.record()["update"]
        self.assertEqual((upd["from"], upd["to"], upd["from_tag"], upd["to_tag"], upd["count"], upd["source"]),
                         (self.head0, v5, "v0.4.0", "v0.5.0", 2, "manual"))

    def test_clone_newer_than_published_is_kept(self) -> None:
        """clone 比最新发布的版本新（以前跟过 main：最新版本的提交是 HEAD 的祖先、又不相等）：不回退、不换成包、也不算被挡住。
        --auto 记 up_to_date，不下包；手动照旧重跑 clone 里的 install（link 模式），第一行说一句不回退"""
        self.publish("v0.4.0", ("第 4 版的一条",), commit=self.head0)
        self.push_change("README.md", "\n还没发版\n", "readme：还没发版")
        self.git(self.clone, "pull", "-q", "--ff-only")
        self.clone_install("--host", "claude")
        p = self.update("--auto")
        self.assertRegex(p.stdout.splitlines()[0], r"drover update --auto：up_to_date（.*没重跑 install）$")
        self.assertEqual((self.record()["result"], "blocked_status" in self.record()), ("up_to_date", False))
        lines = self.update().stdout.splitlines()
        self.assertTrue(lines[0].startswith("drover 已是最新（"), lines[0])
        self.assertTrue(lines[0].endswith("）；装着的比最新发布的版本 v0.4.0 新，不回退"), lines[0])
        self.assertIn("安装：都已是最新", lines)
        self.assertEqual((self.installed(), self.on_disk(), self.installs()), ("src", [], []))
        self.assertNotIn("--fetch", " ".join(self.entry_calls()))

    def test_package_install_failure_keeps_clone(self) -> None:
        """新包的 install 在换指向之前失败：装着的还是 git clone，第一行说没换成发布包；result install_failed、不记 update。
        下次检查接着换（包已经下好），换成了不说"上次没装好"（那句说的是同一份重跑）"""
        self.publish("v0.4.0", ("第 4 版的一条",), commit=self.head0)
        fail = self.state_home / "fake-install-fail"
        fail.write_text("before")
        p = self.update("--auto", rc=1)
        self.assertIn("drover 没换成发布包 v0.4.0（还是 git clone 的 v0.4.0）", p.stdout.splitlines())
        rec = self.record()
        self.assertEqual((rec["result"], "update" in rec, self.installed()), ("install_failed", False, "src"))
        self.assertIn("换指向之前失败", rec["error"])

        fail.unlink()
        lines = self.update("--auto").stdout.splitlines()
        self.assertTrue(lines[1].startswith("drover 已是最新（v0.4.0）；安装换成了发布包"), lines[1])
        self.assertNotIn("上次没装好", lines[1])
        rec = self.record()
        self.assertEqual((self.installed(), rec["result"], "error" in rec), ("v0.4.0", "up_to_date", False))


class GitCopyToPackageTests(GitInstallTestBase):
    """copy 模式装的老用户：装着的是副本 ~/.drover/pkg（真目录，带 .drover-copy 标记），clone 只是来源。"""
    install_args = ("--mode", "copy", "--host", "claude")

    def test_copy_install_switches_to_package(self) -> None:
        """copy 模式也换：装着的提交取副本标记里的，clone 在哪取安装记录里的；换成了 pkg 是指向 releases/<版本> 的软链，
        第一行写的是 clone 的路径，clone 原样"""
        self.publish("v0.4.0", ("第 4 版的一条",), commit=self.head0)
        self.assertFalse(self.pkg_dir.is_symlink())
        self.assertIn("装着的：git clone ~/.drover/src（copy 模式）", self.update("--dry-run").stdout)
        lines = self.update("--auto").stdout.splitlines()
        self.assertEqual(lines[1], "drover 已是最新（v0.4.0）；安装换成了发布包（~/.drover/releases/v0.4.0），"
                                   "原来的 clone ~/.drover/src 不再使用、没删")
        self.assertTrue(self.pkg_dir.is_symlink())
        self.assertEqual((self.installed(), self.installs()),
                         ("v0.4.0", [("v0.4.0", ["--json", "--mode", "release", "--host", "claude"])]))
        self.assertEqual((self.clone_state(), self.record()["result"]), ((self.head0, ""), "up_to_date"))

    def test_copy_not_a_release_needs_reinstall_in_clone(self) -> None:
        """copy 模式被"装着的提交不是发布过的版本"挡住：装着的提交取的是副本标记里的，办法里在切 clone 之后多一步
        "在 clone 里重跑 ./install.sh --mode copy --host …"（模式、宿主照安装记录）。只把 clone 切到发布的版本，副本没变，
        还是被挡住；照写的参数在 clone 里重装之后，装着的还是副本、已是发布的版本，再跑就换成发布包"""
        v4 = self.push_change("README.md", "\n第 4 版\n", "readme：第 4 版")
        self.git(self.dev, "tag", "-a", "v0.4.0", "-m", "release v0.4.0")
        self.git(self.dev, "push", "-q", "origin", "refs/tags/v0.4.0")
        self.publish("v0.4.0", ("第 4 版的一条",), commit=v4)
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual((rec["result"], rec["blocked_status"]), ("blocked", "not_release"))
        self.assertIn("想换成发布包，先把 clone 切到发布的版本（git -C ~/.drover/src fetch --tags，再 git -C ~/.drover/src "
                      "checkout v0.4.0），在 clone 里重跑 ./install.sh --mode copy --host claude（装着的是 clone 的副本，"
                      "重跑了它才换到这一版），再跑 ~/.drover/bin/drover update", rec["error"])

        self.git(self.clone, "fetch", "-q", "--tags")
        self.git(self.clone, "checkout", "-q", "v0.4.0")
        self.update("--auto", rc=1)
        self.assertEqual((self.record()["blocked_status"], self.installed(), self.installs()), ("not_release", "pkg", []))

        self.clone_install("--mode", "copy", "--host", "claude")
        self.assertFalse(self.pkg_dir.is_symlink())
        self.update("--auto")
        rec = self.record()
        self.assertEqual((self.installed(), rec["result"], "blocked_status" in rec), ("v0.4.0", "up_to_date", False))

    def test_copy_not_a_release_without_clone_says_rerun_installer(self) -> None:
        """copy 模式装完把 clone 删了、装着的提交又不是发布过的版本：留着 git、切 clone 的两个办法都用不上（以前照着
        <clone> 这个占位符写），只给一条——重跑安装命令（带上安装记录里的宿主），并说明这样会换成最新的发布包"""
        v4 = self.push_change("README.md", "\n第 4 版\n", "readme：第 4 版")
        self.publish("v0.4.0", ("第 4 版的一条",), commit=v4)
        shutil.rmtree(self.clone)
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual((rec["result"], rec["blocked_status"], self.installed()), ("blocked", "not_release", "pkg"))
        self.assertIn(f"重跑一遍安装命令（{INSTALL_CMD} --host claude）", rec["error"])
        self.assertIn("换成最新的发布包（现在是 v0.4.0）", rec["error"])
        for unusable in ("<clone>", "update_channel", "git -C", "./install.sh"):
            self.assertNotIn(unusable, rec["error"])


class GitBlockedTests(GitInstallTestBase):
    def test_dirty_clone_is_not_switched(self) -> None:
        """clone 里有已跟踪文件的改动：换成包就不带它们了，下载前就挡住——不下包、不跑 install、pkg 还指着 clone、改动原样。
        --auto 记 blocked / dirty，原因里写两个办法（留着 git：通道改成 main；换成包：先把改动 stash 再跑 drover update，
        不说"提交"：提交了 HEAD 就不在发布的版本上了）；
        手动退出码 1；--dry-run 也说不能更新。改动收起来以后再跑就换过去，blocked_status 清掉"""
        self.publish("v0.4.0", ("第 4 版的一条",), commit=self.head0)
        readme = self.clone / "README.md"
        readme.write_text(readme.read_text() + "\n本地改动，没提交\n")
        state = self.clone_state()
        self.assertNotEqual(state[1], "")
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual((rec["result"], rec["blocked_status"]), ("blocked", "dirty"))
        for word in ("README.md", '"update_channel": "main"', "git -C ~/.drover/src stash", "~/.drover/bin/drover update"):
            self.assertIn(word, rec["error"])
        first = self.update(rc=1).stdout.splitlines()[0]
        self.assertTrue(first.startswith("drover 没更新（没换版本、没重跑 install）："), first)
        out = self.update_json("--dry-run", rc=1)
        self.assertEqual((out["ok"], out["status"]), (False, "dirty"))
        self.assertEqual((self.installed(), self.on_disk(), self.installs(), self.clone_state()), ("src", [], [], state))
        self.assertNotIn("--fetch", " ".join(self.entry_calls()))

        self.git(self.clone, "checkout", "-q", "--", "README.md")
        self.update("--auto")
        rec = self.record()
        self.assertEqual((self.installed(), rec["result"], "blocked_status" in rec), ("v0.4.0", "up_to_date", False))

    def test_head_not_a_release_is_not_switched(self) -> None:
        """clone 的 HEAD 不是发布过的版本（新包的清单里没有这个提交，最新版本的提交也不在它的历史上）：这要下了包才查得到，
        下完包、跑 install 之前挡住——pkg 还指着 clone、没跑 install、clone 原样。--auto 记 blocked / not_release，原因里
        写两个办法（link 模式切了 clone 装着的就变了，不用重跑 install.sh）；下好的版本目录留着（入口脚本下次直接用它，
        不重下）"""
        self.publish("v0.4.0", ("第 4 版的一条",))
        state = self.clone_state()
        self.update("--auto", rc=1)
        rec = self.record()
        self.assertEqual((rec["result"], rec["blocked_status"]), ("blocked", "not_release"))
        for word in ("不是发布过的版本", '"update_channel": "main"', "~/.drover/bin/drover update",
                     "想换成发布包，先把 clone 切到发布的版本（git -C ~/.drover/src fetch --tags，再 git -C ~/.drover/src "
                     "checkout v0.4.0），再跑 ~/.drover/bin/drover update"):
            self.assertIn(word, rec["error"])
        out = self.update_json(rc=1)
        self.assertEqual((out["status"], "after" in out, "install" in out), ("not_release", False, False))
        self.assertEqual((self.installed(), self.on_disk(), self.installs(), self.clone_state()),
                         ("src", ["v0.4.0"], [], state))


if __name__ == "__main__":
    unittest.main(verbosity=2)
