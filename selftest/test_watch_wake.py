"""watch --main --wake：一直跑着，有事件时经飞书插件的 send-main.mjs 把事件行送进主会话（叫醒它）。

背景：Codex 的后台命令退出时不会叫醒对话，主会话以前只能在一轮里前台等 watch --main，这一轮几个小时不结束；飞书插件把它当成
在忙，消息暂存到这一轮结束才送，回答也要等这一轮结束才取得到。--wake 放在后台终端里，主会话等的时候是空闲的。
这里核对：有事件时调了发送脚本、带的是事件行；送不进去时这件事下次还报（去重记录里已经是"报过了"）；没有插件、送不进去时
说清原因和退路；重复起不多一个、不多报；一直跑着，来一批送一批；起它的进程不在了自己退出；不带 --wake 的 watch --main 不变。
假插件（fake_plugin / send_calls）用看板用例的那一套：bin/run-node.sh 记下参数，打印 send-reply.json。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from unittest import mock

import test_board  # 假插件在 BoardTestCase 上；只引模块，不把它的用例类带进本文件
from selftest_support import FakeClock, events, wait_for

FAST = ["--interval", "0.2"]
PREFIX = '追踪事件（不是用户的话，按"追踪与转达"逐行处理）：'
FALLBACK = "改用前台等法"
NO_PLUGIN = "飞书插件没装或版本太旧"
REFUSED = {"ok": False, "error": "herdr 连不上（/tmp/x.sock）：server_not_running"}


class WatchWakeTests(test_board.BoardTestCase):
    def orchs(self, *names: str) -> None:
        """把这几个编排者登记进假 herdr（停着、屏幕正常），已经登记的不动。对着正在跑的 watch 加任务的用例在起 watch 之前调：
        假 herdr 每次读屏都把整个状态文件读出来再写回去，watch 跑着的时候用例再改这个文件，两边会互相盖掉。"""
        agents = self.herdr_state().get("agents") or {}
        new = {name: {"status": "done", "screen": test_board.NORMAL} for name in names if name not in agents}
        if new:
            self.set_agents(**agents, **new)

    def decide(self, slug: str, name: str) -> None:
        """一个顶层任务：rollup 是等你决定、主会话没读过，编排者停着 → watch --main 报 rollup:等你决定。
        任务是一下子出现的：在状态目录外面建好，编排者先登记，最后把目录改名进状态目录。有的用例对着正在跑的 watch 加任务，
        一步步建的话它那一轮可能看到半个任务（有 orch.json，还没有 rollup、编排者）：先单报一行 gone，下一轮才报 rollup，
        一件事分成两次送。"""
        staging = self.tmp / "staging"
        with mock.patch.object(self, "state", staging):
            self.task(slug, name, "等你决定", sections={"需要你决定": ["- 选 A 还是 B"]}, age=test_board.HOUR)
        self.orchs(name)
        os.rename(staging / slug, self.state / slug)

    def wake(self, *args: str, on_sleep=None, setup=None) -> tuple:
        """在进程里跑 watch --main --wake（假时钟），返回 (退出码, 全部输出)。setup 见 drover_in_process。"""
        p = self.drover_in_process("watch", "--main", "--wake", *FAST, *args, rc=None,
                                   clock=FakeClock(on_sleep=on_sleep, limit=90), setup=setup)
        return p.returncode, p.stdout

    def reply(self, root: Path, value: dict) -> None:
        (root / "send-reply.json").write_text(json.dumps(value, ensure_ascii=False))

    def pending(self) -> list:
        try:  # 不先看在不在再读：正在跑的 watch 可能正好在这中间把它删了
            return json.loads((self.state / "main-wake-pending.json").read_text())["lines"]
        except FileNotFoundError:
            return []

    def wait_sent(self, root: Path, count: int) -> bool:
        """等正在跑的 watch 把第 count 次发送做完：发送脚本被调了 count 次，而且待送记录空了。只等"调用被记下"不够：假插件一被
        调用就记下，watch 要等它回执、再把这几行从待送记录里去掉才算送完；在这中间杀掉它，下一个 watch 照设计会把留着的行再送
        一次。行是先记进待送记录再送的，所以"调用有了、记录空了"只会出现在送完之后。"""
        return wait_for(lambda: len(self.send_calls(root)) == count and self.pending() == [])

    def rounds_pass(self, count: int) -> bool:
        """等正在跑的 watch 再跑完 count 轮：它每轮开头写一次心跳，看到心跳的时间变了 count + 1 次就是了（第一次变是某一轮开始，
        之后每变一次是上一轮跑完）。给"没有多送"这种断言留出确定的几轮；睡固定的秒数的话，机器忙的时候它跑了几轮不一定。"""
        beat = self.state / "main-watch-live.json"
        seen = [json.loads(beat.read_text())["at"]]

        def moved() -> bool:
            at = json.loads(beat.read_text())["at"]
            if at != seen[-1]:
                seen.append(at)
            return len(seen) > count + 1

        return wait_for(moved)

    def sent_texts(self, root: Path) -> list:
        """每次调发送脚本带的 --text；别的参数必须是看板那条合同的写法。"""
        texts = []
        for call in self.send_calls(root):
            self.assertEqual(call[:5], [str(root), "src/actions/send-main.mjs", "--source", "board", "--text"], call)
            texts.append("\n".join(call[5:]))
        return texts

    def test_event_goes_into_main_session(self) -> None:
        """有事件：调插件的 bin/run-node.sh src/actions/send-main.mjs --source board --text "<追踪事件：事件行>"（和看板同一条
        合同，不带 [看板] 前缀，插件自己加），输出里照样有 EVENT 行和一行 WAKE sent；送进去了不留待送记录；重起不再送"""
        root = self.fake_plugin()
        self.decide("t-a", "orch-a")
        rc, out = self.wake("--until-event")
        self.assertEqual(rc, 0, out)
        self.assertEqual(events(out), ["EVENT orch-a rollup:等你决定"])
        texts = self.sent_texts(root)
        self.assertEqual(len(texts), 1, texts)
        self.assertRegex(texts[0], "^" + re.escape(PREFIX) + r"EVENT orch-a rollup:等你决定 @\d\d:\d\d:\d\d$")
        self.assertIn("WAKE sent 1：已送进主会话", out)
        self.assertEqual(self.pending(), [])
        rc, out = self.wake("--until-event", "--timeout", "2")
        self.assertEqual((rc, events(out)), (0, ["EVENT timeout"]), out)
        self.assertEqual(len(self.send_calls(root)), 1)
        self.assertIn("WATCHING pid=", out)

    def test_failed_send_is_reported_again(self) -> None:
        """送不进去：退出码 3，输出 WAKE-UNAVAILABLE、原因和退路；去重记录里已经记成报过，但事件行留在 main-wake-pending.json。
        下一次不带 --wake 的 watch --main 先把它原样报出来、清掉，再下一次不重报"""
        root = self.fake_plugin(reply=REFUSED)
        self.decide("t-a", "orch-a")
        rc, out = self.wake("--until-event")
        self.assertEqual(rc, 3, out)
        self.assertIn(f"WAKE-UNAVAILABLE {REFUSED['error']}。{FALLBACK}", out)
        held = self.pending()
        self.assertEqual([line.split(" @")[0] for line in held], ["EVENT orch-a rollup:等你决定"])
        self.assertTrue(json.loads((self.state / "t-a" / "main-watch.json").read_text()).get("rollup_emitted"))
        rc, evs, _ = self.watch("--main", "--until-event", *FAST, "--timeout", "2")
        self.assertEqual((rc, evs), (0, ["EVENT orch-a rollup:等你决定"]))
        self.assertEqual(self.pending(), [])
        rc, evs, _ = self.watch("--main", "--until-event", *FAST, "--timeout", "2")
        self.assertEqual((rc, evs), (0, ["EVENT timeout"]))
        self.assertEqual(len(self.send_calls(root)), 1)

    def test_failed_send_goes_out_on_next_wake(self) -> None:
        """送不进去之后插件好了：再起 --wake，第一轮就把留着的那一行送进去（带的是原来那一行，时间不变），然后才说 WATCHING"""
        root = self.fake_plugin(reply=REFUSED)
        self.decide("t-a", "orch-a")
        self.assertEqual(self.wake("--until-event")[0], 3)
        held = self.pending()
        self.reply(root, {"ok": True, "result": "queued", "reason": "codex-busy", "notice": "主会话在忙，已排队"})
        rc, out = self.wake("--until-event")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.sent_texts(root)[-1], PREFIX + held[0])
        self.assertIn("WAKE sent 1：主会话在忙，已排队", out)
        self.assertLess(out.index("WAKE sent 1"), out.index("WATCHING pid="))
        self.assertEqual(self.pending(), [])

    def test_no_plugin_says_why(self) -> None:
        """没装插件、插件太旧（没有 send-main.mjs）：立刻退出，退出码 3，说清原因和退路；不进循环（不写心跳、不算事件）"""
        self.decide("t-a", "orch-a")
        for install in (None, lambda: self.fake_plugin(script=False)):
            if install:
                install()
            rc, out = self.wake()
            self.assertEqual(rc, 3, out)
            self.assertEqual(out.strip(), f"WAKE-UNAVAILABLE {NO_PLUGIN}。{FALLBACK}：用户说\"等着\"时跑 drover watch --main "
                                          "--until-event --timeout 600 阻塞等待；没送进去的事件下一次 watch --main 会再报")
            self.assertFalse((self.state / "main-watch-live.json").exists())
            self.assertFalse((self.state / "t-a" / "main-watch.json").exists())

    def test_first_round_failure_exits_at_once(self) -> None:
        """不带 --until-event：起来的第一轮就送不进去，当场退出（退出码 3、WAKE-UNAVAILABLE），不说 WATCHING：
        起它的那一轮只看开头的输出，要在这里就知道叫醒不了"""
        self.fake_plugin(reply=REFUSED)
        self.decide("t-a", "orch-a")
        rc, out = self.wake()
        self.assertEqual(rc, 3, out)
        self.assertIn("WAKE-UNAVAILABLE", out)
        self.assertNotIn("WATCHING", out)
        self.assertEqual(len(self.pending()), 1)

    def test_keeps_trying_then_gives_up(self) -> None:
        """挂上以后才送不进去：每轮接着试（WAKE failed 只说一次），连着 60 秒不行才退出（退出码 3），事件留着；
        中途好了就送进去、接着跑"""
        root = self.fake_plugin()

        def break_plugin() -> None:
            self.reply(root, REFUSED)
            self.decide("t-a", "orch-a")

        rc, out = self.wake("--interval", "5", on_sleep={1: break_plugin})
        self.assertEqual(rc, 3, out)
        self.assertEqual(out.count("WAKE failed："), 1, out)
        self.assertLess(out.index("WATCHING pid="), out.index("WAKE failed："))
        self.assertIn("WAKE-UNAVAILABLE", out)
        self.assertGreater(len(self.send_calls(root)), 5)
        self.assertEqual(len(self.pending()), 1)

        fixed = {"ok": True, "result": "delivered", "reason": "ready", "notice": "已送进主会话"}
        (self.state / "main-wake-pending.json").unlink()
        self.reply(root, fixed)

        def break_again() -> None:
            self.reply(root, REFUSED)
            self.decide("t-b", "orch-b")

        rc, out = self.wake("--timeout", "30", on_sleep={1: break_again, 8: lambda: self.reply(root, fixed)})
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("WAKE failed："), 1, out)
        self.assertIn("WAKE sent 1：已送进主会话", out)
        self.assertEqual(events(out)[-1], "EVENT timeout")
        self.assertEqual(self.pending(), [])

    def test_second_start_exits_and_nothing_is_sent_twice(self) -> None:
        """一直跑着、来一批送一批；已经有一个在跑时再起一个：说 WATCHING already pid=<那一个>，立刻退出（退出码 0），
        同一件事只送一次；送完之后它被杀掉、再起一个：没有要补送的，第一行就是 WATCHING。
        每一步都等前一次发送做完（wait_sent）再动手；杀在"已送出、还没清待送记录"之间时下一个会再送一次，那是设计，不归这条管"""
        root = self.fake_plugin()
        self.orchs("orch-a", "orch-b")
        first = self.start_watch("--main", "--wake", *FAST)
        self.assertRegex(first.stdout.readline(), rf"^WATCHING pid={first.pid}：")
        again = self.drover("watch", "--main", "--wake", *FAST).stdout
        self.assertRegex(again, rf"^WATCHING already pid={first.pid}：")
        self.decide("t-a", "orch-a")
        self.assertTrue(self.wait_sent(root, 1))
        self.assertIn("WATCHING already", self.drover("watch", "--main", "--wake", *FAST).stdout)
        self.assertTrue(self.rounds_pass(3))
        self.assertEqual(len(self.send_calls(root)), 1)
        self.assertRegex(self.sent_texts(root)[0], "^" + re.escape(PREFIX) + r"EVENT orch-a rollup:等你决定 @\d\d:\d\d:\d\d$")
        self.assertIsNone(first.poll())
        self.decide("t-b", "orch-b")
        self.assertTrue(self.wait_sent(root, 2))
        self.assertRegex(self.sent_texts(root)[1], "^" + re.escape(PREFIX) + r"EVENT orch-b rollup:等你决定 @\d\d:\d\d:\d\d$")
        self.assertIsNone(first.poll())
        first.kill()
        first.wait(10)
        fresh = self.start_watch("--main", "--wake", *FAST)
        self.assertRegex(fresh.stdout.readline(), rf"^WATCHING pid={fresh.pid}：")
        self.assertEqual(len(self.send_calls(root)), 2)

    def wake_field(self) -> str:
        return json.loads(self.drover("board", "--json").stdout)["drover"]["wake"]

    def test_board_json_says_whether_it_is_running(self) -> None:
        """board --json 的 drover.wake（Codex 主会话看到 missing 才挂追踪）：没起过是 missing；带 --wake 的在跑是 running；
        它被杀了（/stop、退出带走）马上是 missing；心跳是不带 --wake 的 watch 写的、心跳停了 5 分钟以上，也是 missing"""
        self.fake_plugin()
        self.assertEqual(self.wake_field(), "missing")
        first = self.start_watch("--main", "--wake", *FAST)
        self.assertRegex(first.stdout.readline(), rf"^WATCHING pid={first.pid}：")
        self.assertEqual(self.wake_field(), "running")
        first.kill()
        first.wait(10)
        self.assertEqual(self.wake_field(), "missing")
        beat = self.state / "main-watch-live.json"
        mine = {"pid": os.getpid(), "at": time.time(), "wake": True}  # 这个进程一定在
        beat.write_text(json.dumps(mine))
        self.assertEqual(self.wake_field(), "running")
        beat.write_text(json.dumps({**mine, "wake": False}))
        self.assertEqual(self.wake_field(), "missing")
        beat.write_text(json.dumps({**mine, "at": time.time() - 301}))
        self.assertEqual(self.wake_field(), "missing")
        beat.write_text(json.dumps({"pid": os.getpid(), "at": time.time()}))  # 旧版本写的心跳没有 wake
        self.assertEqual(self.wake_field(), "missing")

    def test_exits_when_its_starter_is_gone(self) -> None:
        """起它的进程不在了（父进程变了）：下一轮说一声退出，退出码 0，不再送"""
        root = self.fake_plugin()
        gone: list = []

        def leave() -> None:
            gone.append(True)
            self.decide("t-a", "orch-a")

        with mock.patch.object(os, "getppid", lambda: 1 if gone else 4242):
            rc, out = self.wake(on_sleep={1: leave})
        self.assertEqual(rc, 0, out)
        self.assertIn("WAKE stopped：起这条命令的进程不在了", out)
        self.assertEqual(self.send_calls(root), [])

    def test_swaps_to_new_code_after_update(self) -> None:
        """磁盘上的 drover 换了版本（自动更新）：之后每一轮都去换新代码（board_reexec，试跑的是 watch）；没换成同一个原因只说
        一次，接着用旧代码跑、事件照样送。不带 --wake 的不查版本、不换"""
        root = self.fake_plugin()
        version, calls = ["v1"], []

        def setup(d) -> None:
            d.drover_version = lambda root=None: version[0]
            d.board_reexec = lambda saved, probe: calls.append((saved, probe)) or "新代码跑不起来（假的）"

        rc, out = self.wake("--timeout", "2", setup=setup,
                            on_sleep={1: lambda: version.__setitem__(0, "v2"), 3: lambda: self.decide("t-a", "orch-a")})
        self.assertEqual(rc, 0, out)
        self.assertGreater(len(calls), 2, out)
        self.assertEqual(set(calls), {(None, "watch")})
        self.assertEqual(out.count("WAKE 没换成新代码：新代码跑不起来（假的）；接着用旧代码，下一轮再试"), 1, out)
        self.assertEqual(len(self.sent_texts(root)), 1, out)
        calls.clear()
        version[0] = "v1"
        p = self.drover_in_process("watch", "--main", *FAST, "--timeout", "2", rc=None, setup=setup,
                                   clock=FakeClock(on_sleep={1: lambda: version.__setitem__(0, "v2")}, limit=90))
        self.assertEqual((p.returncode, calls), (0, []), p.stdout)

    def test_swaps_when_entry_points_elsewhere(self) -> None:
        """包形态每版一个目录，更新是把 pkg 软链换个指向，旧目录的内容不变：只比版本发现不了。入口现解析出的包目录变了就去换
        新代码，版本没变（老用户从 git clone 换成同一提交的包）、取不到也换；那一瞬间解析不到可执行文件（install 正在换软链）
        当没变，不换、不说"没换成"。不带 --wake 的不查、不换"""
        self.fake_plugin()
        target, calls = [None], []
        new = self.tmp / "releases" / "v0.2.0"
        self.write_files(new, {"bin/drover": "#!/bin/sh\n"})

        def run(*args: str, version, moved: Path) -> str:
            def setup(d) -> None:
                d.drover_version = lambda root=None: version
                d.entry_root = lambda: target[0] or d.PKG_ROOT
                d.board_reexec = lambda saved, probe: calls.append((saved, probe)) or "新代码跑不起来（假的）"

            calls.clear()
            target[0] = None
            p = self.drover_in_process("watch", "--main", *args, *FAST, "--timeout", "2", rc=0, setup=setup,
                                       clock=FakeClock(on_sleep={1: lambda: target.__setitem__(0, moved)}, limit=90))
            return p.stdout

        for version in ("v1", None):
            with self.subTest(version=version):
                out = run("--wake", version=version, moved=new)
                self.assertGreater(len(calls), 1, out)
                self.assertEqual(set(calls), {(None, "watch")})
                self.assertEqual(out.count("WAKE 没换成新代码：新代码跑不起来（假的）；接着用旧代码，下一轮再试"), 1, out)
        out = run("--wake", version="v1", moved=self.tmp / "releases" / "missing")
        self.assertEqual(calls, [], out)
        self.assertNotIn("没换成新代码", out)
        out = run(version="v1", moved=new)
        self.assertEqual(calls, [], out)

    def test_plain_main_watch_unchanged(self) -> None:
        """不带 --wake 的 watch --main 和以前一样：只输出 EVENT 行、报完退出，不调发送脚本、不写待送记录，装着插件也一样"""
        root = self.fake_plugin()
        self.decide("t-a", "orch-a")
        p = self.drover_in_process("watch", "--main", "--until-event", *FAST, "--timeout", "2", rc=0)
        self.assertRegex(p.stdout, r"^EVENT orch-a rollup:等你决定 @\d\d:\d\d:\d\d\n$")
        self.assertEqual(self.send_calls(root), [])
        self.assertFalse((self.state / "main-wake-pending.json").exists())
        p = self.drover_in_process("watch", "--main", "--until-event", *FAST, "--timeout", "2", rc=0)
        self.assertRegex(p.stdout, r"^EVENT timeout @\d\d:\d\d:\d\d\n$")

    def test_text_is_cut_by_lines_and_repeats_merge(self) -> None:
        """一次最多 1500 字，按行截，放不下的留给下一轮；没送进去期间同一件事又报了一次，只留新的那一行"""
        d = self.load_drover()
        lines = [f"EVENT orch-{i:03d} rollup:等你决定 @12:00:{i % 60:02d}" for i in range(80)]
        text, taken = d.main_wake_text(lines)
        self.assertLessEqual(len(text), d.MAIN_WAKE_TEXT_MAX)
        self.assertEqual(text, PREFIX + "；".join(taken))
        self.assertEqual(taken, lines[:len(taken)])
        self.assertTrue(0 < len(taken) < len(lines))
        self.assertEqual(d.main_wake_text(["x" * 3000])[1], ["x" * 3000])
        merged = d.main_wake_merge(["EVENT a blocked @12:00:00", "EVENT b gone @12:00:01"], ["EVENT a blocked @12:10:00"])
        self.assertEqual(merged, ["EVENT b gone @12:00:01", "EVENT a blocked @12:10:00"])

    def test_only_blocked_text_reminds_to_stay_silent(self) -> None:
        """送进主会话的那句话里全是 blocked：最后一个事件在时间前面带提醒，每一段照样是 EVENT … @时:分:秒（插件按它认这是追踪送来的、
        不是用户的话，认不出就把 Codex 还没答的提问当成已答）；混有别的事件时不带。算进字数上限；送完去掉的、留着下次送的都是原来的行"""
        root = self.fake_plugin()
        self.task("t-b", "orch-b", "进行中", age=test_board.HOUR)
        self.set_agents(**{"orch-b": {"status": "blocked", "screen": test_board.BASH_DIALOG}})
        rc, out = self.wake("--until-event")
        self.assertEqual(rc, 0, out)
        hint = "（非破坏性的批完照常追踪，不向用户写文字，系统催你说话时只回「已批」）"
        text = self.sent_texts(root)[0]
        self.assertRegex(text, "^" + re.escape(PREFIX + "EVENT orch-b blocked" + hint) + r" @\d\d:\d\d:\d\d$")
        self.assertEqual(self.pending(), [])

        d = self.load_drover()
        for lines, hinted in ((["EVENT a blocked @12:00:00", "EVENT b blocked @12:00:00"], True),
                              (["EVENT a blocked @12:00:00", "EVENT b rollup:完成 @12:00:00"], False),
                              (["EVENT drover updated(v1..v2) @12:00:00"], False)):
            text, taken = d.main_wake_text(lines)
            self.assertEqual(taken, lines)
            self.assertEqual(text.count(hint), int(hinted), text)
            for part in text[len(PREFIX):].split("；"):
                self.assertRegex(part, r"^EVENT .+ @\d{2}:\d{2}:\d{2}$")
        many = [f"EVENT orch-{i:03d} blocked @12:00:{i % 60:02d}" for i in range(80)]
        text, taken = d.main_wake_text(many)
        self.assertLessEqual(len(text), d.MAIN_WAKE_TEXT_MAX)
        self.assertEqual((text.count(hint), taken), (1, many[:len(taken)]))

    def test_usage(self) -> None:
        p = self.drover("watch", "--wake", "orch-a", rc=2)
        self.assertIn("--wake 只给 watch --main 用", p.stderr)
