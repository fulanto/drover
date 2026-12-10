#!/usr/bin/env python3
"""herdr 在哪：drover 调 herdr 都先找用户自己的（PATH 上的，没有再看 herdr 官方安装目录），都没有才用发布包自带的那份。

自带那份的位置：程序文件 <状态目录>/tools/herdr/<版本>/herdr，正在用的那一版是软链 <状态目录>/tools/herdr/bin/herdr ->
../<版本>/herdr。这里往这些位置放假 herdr（selftest_fakes 的那一份）：它按自己所在的目录找状态文件、记调用，所以"打到了
哪一份"看哪个目录里有调用记录。only_bundled 之后 self.fakebin 换成那个版本目录，set_herdr_state / herdr_calls 跟着认它。
发布包形态的 drover 是临时目录里的一份 bin/drover + RELEASE.json（package）；直接跑本 worktree 的那份是 git 形态。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from typing import Optional

import selftest_fakes
import test_start
from selftest_support import DROVER, DroverTestCase

PINNED, OLD = "9.9.9", "9.9.8"
INSTALL_CMD = "curl -fsSL https://github.com/fulanto/drover/releases/latest/download/install.sh | sh -s --"
HERDR_INSTALL_URL = "https://herdr.dev/tui/docs/install/"
NO_HERDR_YET = "还没有 herdr 命令"
INSIDE = {"HERDR_ENV": "1"}
DESKTOP = {"HC_TERMINAL_ID": "t1"}
RUN_NODE = """#!/bin/bash
printf '%s' "${HERDR_BIN_PATH-unset}" > "$(dirname "$0")/../seen-herdr-bin"
echo '{"ok": true, "notice": "sent"}'
"""


class Bundled:
    """给用例加上：自带位置上的假 herdr、PATH 上不留 herdr、发布包形态的 drover。"""

    def tools(self) -> Path:
        return self.state / "tools" / "herdr"

    def link(self) -> Path:
        return self.tools() / "bin" / "herdr"

    def drop_path_herdr(self) -> None:
        """PATH 上不留 herdr：fakebin 里的假 herdr 拿走，PATH 上别的有 herdr 的目录（本机真的那份）去掉。"""
        (self.fakebin / "herdr").unlink()
        self.env["PATH"] = os.pathsep.join(d for d in self.env["PATH"].split(os.pathsep) if not (Path(d) / "herdr").exists())
        self.assertIsNone(shutil.which("herdr", path=self.env["PATH"]))

    def bundle(self, version: str, state: Optional[dict] = None) -> Path:
        """自带位置上放 version 这一版的假 herdr，返回它的目录（它的状态文件、调用记录都在这里）。"""
        folder = self.tools() / version
        folder.mkdir(parents=True)
        selftest_fakes.place(folder / "herdr", selftest_fakes.FAKE_HERDR.replace("{python}", sys.executable, 1))
        (folder / "herdr-state.json").write_text(json.dumps(state or {"agents": {}, "worktrees": []}))
        return folder

    def point_link(self, version: str) -> None:
        self.link().parent.mkdir(parents=True, exist_ok=True)
        self.link().unlink(missing_ok=True)
        self.link().symlink_to(Path("..") / version / "herdr")

    def only_bundled(self, version: str = PINNED, **state) -> Path:
        """这台机器只有自带那份：PATH 上没有 herdr，软链指着 version。之后假 herdr 的状态和调用记录认那个版本目录。"""
        self.drop_path_herdr()
        self.fakebin = self.bundle(version, {"agents": {}, "worktrees": [], **state})
        self.point_link(version)
        return self.fakebin

    def package(self, herdr: str = PINNED) -> Path:
        """发布包形态的 drover：返回包里的 bin/drover（包根的 RELEASE.json 钉的 herdr 是 herdr 这一版）。"""
        root = self.tmp / "pkg"
        (root / "bin").mkdir(parents=True, exist_ok=True)
        shutil.copy2(DROVER, root / "bin" / "drover")
        (root / "RELEASE.json").write_text(json.dumps(
            {"schema": 1, "version": "v9.0.0", "commit": "c" * 40, "herdr": {"version": herdr, "protocol": 22}}))
        return root / "bin" / "drover"

    @staticmethod
    def calls_in(folder: Path) -> list:
        log = folder / "herdr-calls.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class HerdrBinTests(Bundled, DroverTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.assert_fake_herdr()
        (self.state / "drover-install.json").write_text(json.dumps({"hosts": ["claude"], "mode": "release"}))

    def reads(self) -> list:
        """在进程里把 bin/drover 里每一处直接调 herdr 的都走一遍（包装函数、读屏、读 pane、指纹、列 agent、插件配置目录、
        collect），返回 herdr 被调到的命令的前两个词。"""
        state = self.herdr_state()
        state.update(agents={"w": {"status": "idle", "screen": "hello"}}, plugin_config_dir=str(self.tmp / "plugin-config"))
        self.set_herdr_state(state)
        d = self.load_drover()
        self.assertTrue(d.herdr(["agent", "list"], timeout=30)[0])
        self.assertIn("hello", d.agent_screen("w"))
        d.pane_output("w1:p1")
        self.assertIsNotNone(d.output_fingerprint("w")[0])
        self.assertEqual([a["name"] for a in d.list_agents()], ["w"])
        self.assertTrue(d.oncall_env_view()["path"])
        collected = d.cmd_collect(argparse.Namespace(name="w", slug="s1", lines=50, keep_pane=True, pane="w1:p1"))
        self.assertTrue(collected["ok"], collected)
        return [call[:2] for call in self.herdr_calls()]

    ALL_READS = [["agent", "list"], ["agent", "read"], ["pane", "read"], ["agent", "read"], ["agent", "list"],
                 ["plugin", "config-dir"], ["agent", "read"]]

    def plugin_root(self) -> Path:
        """一个假的飞书插件目录：bin/run-node.sh 把拿到的 HERDR_BIN_PATH 记进 seen-herdr-bin。"""
        d = self.load_drover()
        root = self.tmp / "plugin"
        for rel in (d.ONCALL_STATUS_SCRIPT, d.ONCALL_SEND_SCRIPT):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        (root / "bin").mkdir(exist_ok=True)
        (root / "bin" / "run-node.sh").write_text(RUN_NODE)
        state = self.herdr_state()
        state["plugins"] = [{"plugin_id": d.ONCALL_PLUGIN_ID, "plugin_root": str(root), "version": d.ONCALL_MIN_VERSION,
                             "enabled": True}]
        self.set_herdr_state(state)
        return root

    def seen_by_plugin_scripts(self) -> list:
        """跑插件脚本的两处（status、往主会话送消息）各跑一次，返回脚本每次拿到的 HERDR_BIN_PATH。"""
        root = self.plugin_root()
        d = self.load_drover()
        seen = []
        status, why = d.run_status_script({"plugin_root": str(root), "version": d.ONCALL_MIN_VERSION})
        self.assertEqual((status, why), ({"ok": True, "notice": "sent"}, None))
        seen.append((root / "seen-herdr-bin").read_text())
        self.assertEqual(d.oncall_send_main("你好"), (True, "sent"))
        seen.append((root / "seen-herdr-bin").read_text())
        return seen

    # ---- 用哪一份

    def test_only_bundled_every_call_goes_to_it(self) -> None:
        """PATH 上没有 herdr、自带位置上有：preflight 通过，每一处调用都打到自带那份"""
        self.only_bundled()
        self.assertTrue(self.drover_json("preflight", env=INSIDE)["ok"])
        self.assertEqual(self.herdr_calls(), [["status"]])
        self.assertEqual(self.reads()[1:], self.ALL_READS)

    def test_path_herdr_wins_over_bundled(self) -> None:
        """PATH 上有 herdr、自带位置上也有：都打到 PATH 上那份，自带那份一次没被调"""
        bundled = self.bundle(PINNED)
        self.point_link(PINNED)
        self.assertTrue(self.drover_json("preflight", env=INSIDE)["ok"])
        self.assertEqual(self.reads()[1:], self.ALL_READS)
        self.assertEqual(self.calls_in(bundled), [])

    def test_official_install_dir_wins_over_bundled(self) -> None:
        """PATH 上没有、herdr 官方安装目录（~/.local/bin）里有、自带位置上也有：用官方安装目录里那份（用户自己装的）"""
        bundled = self.only_bundled()
        own = self.home / ".local" / "bin"
        own.mkdir(parents=True)
        selftest_fakes.place(own / "herdr", selftest_fakes.FAKE_HERDR.replace("{python}", sys.executable, 1))
        self.assertTrue(self.drover_json("preflight", env=INSIDE)["ok"])
        self.assertEqual((self.calls_in(own), self.calls_in(bundled)), ([["status"]], []))

    def test_plugin_scripts_get_the_bundled_path(self) -> None:
        """跑飞书插件的脚本：环境里没有 HERDR_BIN_PATH 时带上找到的那份（插件按 HERDR_BIN_PATH 找 herdr，没有才按名字）"""
        self.only_bundled()
        self.assertEqual(self.seen_by_plugin_scripts(), [str(self.link())] * 2)

    def test_plugin_scripts_keep_given_bin_path(self) -> None:
        """环境里已经有 HERDR_BIN_PATH（在 herdr 的 pane 里跑的）：原样留着，不换成找到的那份"""
        self.env["HERDR_BIN_PATH"] = "/from/the/pane/herdr"
        self.assertEqual(self.seen_by_plugin_scripts(), ["/from/the/pane/herdr"] * 2)

    # ---- 找不到的时候

    def test_broken_link_is_not_a_herdr(self) -> None:
        """软链指向的文件没了不算有 herdr。git 形态的安装没带 herdr：说去官方地址装"""
        self.drop_path_herdr()
        self.point_link(PINNED)
        error = self.drover_json("preflight", rc=1, env=INSIDE)["error"]
        self.assertIn("找不到 herdr 命令", error)
        self.assertIn(HERDR_INSTALL_URL, error)
        self.assertNotIn(INSTALL_CMD, error)

    def test_package_without_herdr_says_rerun_installer(self) -> None:
        """发布包形态哪都找不到 herdr：说重跑安装命令把自带的那份取回来（带上安装记录里的宿主），不让去官方地址装"""
        self.drop_path_herdr()
        error = self.drover_json("preflight", rc=1, env=INSIDE, script=self.package())["error"]
        self.assertIn("找不到 herdr 命令", error)
        self.assertIn(f"{INSTALL_CMD} --host claude", error)
        self.assertNotIn(HERDR_INSTALL_URL, error)

    def test_desktop_terminal_with_bundled_herdr(self) -> None:
        """桌面版 Herdr 的终端里：只有自带那份（软链在，或者软链还没建、钉的那份在）不说"还没有 herdr 命令"；发布包形态
        哪都没有才说，办法是重跑安装命令"""
        script = self.package()
        self.only_bundled()
        self.assertNotIn(NO_HERDR_YET, self.drover_json("preflight", rc=1, env=DESKTOP)["error"])
        self.link().unlink()
        self.assertNotIn(NO_HERDR_YET, self.drover_json("preflight", rc=1, env=DESKTOP, script=script)["error"])
        shutil.rmtree(self.tools())
        error = self.drover_json("preflight", rc=1, env=DESKTOP, script=script)["error"]
        self.assertIn(NO_HERDR_YET, error)
        self.assertIn(f"{INSTALL_CMD} --host claude", error)


class BundledStartTests(Bundled, test_start.StartCase):
    """drover start 用自带那份 herdr 时多做的事。"""

    def stopped(self) -> dict:
        """后台没开；裸 herdr 起它时主工作台里有一个空着的 shell pane，主会话起得来。"""
        return {"agents": {}, "worktrees": [], "server": "stopped", "on_server_start": self.main_shell(),
                "starting": {"drover": {"status": "idle"}}}

    def with_main(self) -> dict:
        """后台里已经有主会话（不用再起，drover start 只剩接进去）。"""
        return {"agents": {"drover": self.main_agent()}, "worktrees": []}

    def attaches(self) -> list:
        """裸 herdr 每跑一次一条：{started_server（这一次是不是它把后台起起来的）, exe（被执行的路径）, path（拿到的 PATH）}。"""
        state = self.herdr_state()
        return [{"started_server": a["started_server"], **launch} for a, launch in zip(state["attaches"], state["launches"])]

    def test_server_start_switches_to_pinned_version(self) -> None:
        """后台没开、软链指着旧版本：软链换到钉的版本，起后台的是钉的那份的实际路径（不经软链），PATH 末尾是软链所在的
        目录；别的版本目录删掉，钉的那份、bin、不是版本目录的东西（软链、文件）留着；新建的 herdr 配置关掉
        版本检查；最后接界面用的是软链"""
        script = self.package()
        self.drop_path_herdr()
        old, new = self.bundle(OLD, self.stopped()), self.bundle(PINNED, self.stopped())
        self.point_link(OLD)
        alias, note = self.tools() / "current", self.tools() / "note.txt"
        alias.symlink_to(old)
        note.write_text("")
        self.fakebin = new
        code, out = self.start(script=script)
        self.assertEqual(code, 0, out)
        first, last = self.attaches()[0], self.attaches()[-1]
        self.assertEqual((first["started_server"], first["exe"]), (True, str(new / "herdr")))
        self.assertEqual(first["path"].split(os.pathsep)[-1], str(self.link().parent))
        self.assertEqual(first["path"].split(os.pathsep)[:-1], self.env["PATH"].split(os.pathsep))
        self.assertEqual(os.readlink(self.link()), f"../{PINNED}/herdr")
        self.assertEqual((old.exists(), (new / "herdr").is_file()), (False, True))
        self.assertEqual((alias.is_symlink(), note.is_file()), (True, True))
        self.assertEqual(self.herdr_config.read_text(), "onboarding = false\n\n[update]\nversion_check = false\n")
        self.assertEqual((last["started_server"], last["exe"]), (False, str(self.link())))
        self.assertIn(test_start.UI, out)

    def test_running_server_keeps_link_and_versions(self) -> None:
        """后台开着（跑的是软链指着的旧版本）：软链不换、什么都不删，接进去用的还是软链"""
        script = self.package()
        self.drop_path_herdr()
        old = self.bundle(OLD, self.with_main())
        new = self.bundle(PINNED)
        self.point_link(OLD)
        self.fakebin = old
        code, out = self.start(script=script)
        self.assertEqual(code, 0, out)
        self.assertEqual(os.readlink(self.link()), f"../{OLD}/herdr")
        self.assertEqual(((old / "herdr").is_file(), (new / "herdr").is_file(), self.calls_in(new)), (True, True, []))
        self.assertEqual([a["exe"] for a in self.attaches()], [str(self.link())])

    def test_unreadable_status_keeps_link_and_versions(self) -> None:
        """后台状态认不出（herdr status 报错：后台可能其实开着，跑的是软链指着的旧版本）：照旧去起，起的是软链现在指的
        那一份；软链不换、旧版本目录不删"""
        script = self.package()
        self.drop_path_herdr()
        old = self.bundle(OLD, {**self.with_main(), "fail": {"status": {"code": "timeout"}}})
        new = self.bundle(PINNED)
        self.point_link(OLD)
        self.fakebin = old
        _, out = self.start(script=script)
        self.assertEqual(os.readlink(self.link()), f"../{OLD}/herdr", out)
        self.assertEqual(((old / "herdr").is_file(), (new / "herdr").is_file(), self.calls_in(new)), (True, True, []))
        self.assertEqual([a["exe"] for a in self.attaches()][:1], [str(old / "herdr")], out)

    def test_bad_pinned_version_counts_as_not_pinned(self) -> None:
        """RELEASE.json 里钉的 herdr 版本号不合规矩（不是数字开头、带路径分隔符、带数字英文字母 . _ + - 以外的字符、末尾带
        换行）：当成没钉。不拿它拼路径——那个位置上放着程序也不碰；照软链现在指的那份起，软链不换、别的版本不删"""
        self.drop_path_herdr()
        for version in ("bin", "../x", f"{PINNED}\n", f"{PINNED}版"):
            with self.subTest(version=version):
                shutil.rmtree(self.tools(), ignore_errors=True)
                script = self.package(version)
                old = self.fakebin = self.bundle(OLD, {"agents": {}, "worktrees": [], "server": "stopped",
                                                       "on_server_start": self.with_main()})
                self.point_link(OLD)
                # 版本号是 bin 时拼出来的就是软链自己，那里不另放程序
                spelled = self.bundle(version) if version != "bin" else None
                code, out = self.start(script=script)
                self.assertEqual(code, 0, out)
                self.assertEqual((os.readlink(self.link()), (old / "herdr").is_file()), (f"../{OLD}/herdr", True))
                self.assertEqual(self.attaches()[0]["exe"], str(old / "herdr"))
                self.assertEqual(self.calls_in(spelled) if spelled else [], [])

    def test_link_dir_already_on_path(self) -> None:
        """软链所在的目录已经在 PATH 上（install 把它写进 shell 启动文件之后的常态，herdr 是经 PATH 找到的）、后台没开：
        照样把软链换到钉的版本、用实际路径起后台，PATH 原样（这个目录不重复）"""
        script = self.package()
        self.drop_path_herdr()
        old, new = self.bundle(OLD, self.stopped()), self.bundle(PINNED, self.stopped())
        self.point_link(OLD)
        self.env["PATH"] += os.pathsep + str(self.link().parent)
        self.assertEqual(shutil.which("herdr", path=self.env["PATH"]), str(self.link()))
        self.fakebin = new
        code, out = self.start(script=script)
        self.assertEqual(code, 0, out)
        first = self.attaches()[0]
        self.assertEqual((first["started_server"], first["exe"], first["path"]),
                         (True, str(new / "herdr"), self.env["PATH"]))
        self.assertEqual(first["path"].split(os.pathsep).count(str(self.link().parent)), 1)
        self.assertEqual((os.readlink(self.link()), old.exists()), (f"../{PINNED}/herdr", False))

    def test_path_is_appended_to_not_rebuilt(self) -> None:
        """PATH 里有空项（两个分隔符连着）、软链所在的目录不在里面：起后台时在原来的字符串末尾接上这个目录，前面一个字
        不动"""
        script = self.package()
        self.drop_path_herdr()
        self.fakebin = self.bundle(PINNED, {"agents": {}, "worktrees": [], "server": "stopped",
                                            "on_server_start": self.with_main()})
        self.point_link(PINNED)
        self.env["PATH"] = self.env["PATH"].replace(os.pathsep, os.pathsep * 2, 1)
        self.assertIn("", self.env["PATH"].split(os.pathsep))
        code, out = self.start(script=script)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.attaches()[0]["path"], self.env["PATH"] + os.pathsep + str(self.link().parent))

    def test_missing_link_is_created(self) -> None:
        """软链还没建（install 在用户 PATH 上有自己的 herdr 时不建，后来他卸了）、钉的那份在：建好软链再起"""
        script = self.package()
        self.drop_path_herdr()
        self.fakebin = self.bundle(PINNED, self.stopped())
        code, out = self.start(script=script)
        self.assertEqual(code, 0, out)
        self.assertEqual(os.readlink(self.link()), f"../{PINNED}/herdr")
        self.assertEqual(self.attaches()[0]["exe"], str(self.fakebin / "herdr"))

    def test_users_own_herdr_is_left_alone(self) -> None:
        """用户 PATH 上有自己的 herdr：用他那份起，PATH 不加东西，自带的软链和各个版本都不动，配置里不替他关版本检查"""
        script = self.package()
        old, new = self.bundle(OLD), self.bundle(PINNED)
        self.point_link(OLD)
        self.herdr(**{k: v for k, v in self.stopped().items() if k not in ("agents", "worktrees")})
        code, out = self.start(script=script)
        self.assertEqual(code, 0, out)
        first = self.attaches()[0]
        self.assertEqual((first["exe"], first["path"]), (str(self.fakebin / "herdr"), self.env["PATH"]))
        self.assertEqual((os.readlink(self.link()), old.is_dir(), self.calls_in(old), self.calls_in(new)),
                         (f"../{OLD}/herdr", True, [], []))
        self.assertEqual(self.herdr_config.read_text(), "onboarding = false\n")

    def test_git_install_uses_the_link_as_it_is(self) -> None:
        """git 形态的安装（没有钉的版本）、PATH 上没有 herdr、软链在：照软链指的那份起，不换、不删别的版本"""
        self.drop_path_herdr()
        self.fakebin = self.bundle(OLD, self.stopped())
        other = self.bundle(PINNED)
        self.point_link(OLD)
        code, out = self.start()
        self.assertEqual(code, 0, out)
        first = self.attaches()[0]
        self.assertEqual((first["exe"], first["path"].split(os.pathsep)[-1]),
                         (str(self.fakebin / "herdr"), str(self.link().parent)))
        self.assertEqual((os.readlink(self.link()), other.is_dir()), (f"../{OLD}/herdr", True))


if __name__ == "__main__":
    unittest.main()
