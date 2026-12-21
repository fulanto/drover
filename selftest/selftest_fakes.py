"""selftest 用的假可执行文件：假 herdr、假 vitest / tsc / eslint / pytest。install() 把它们放进每个用例的临时目录
（每个进程写一次、各用例硬链接，见 place）。假 ssh 只有测联网重试的用例按需装（install_ssh，见 FAKE_SSH）；
假 pnpm / npm / uv 只有 deps 的用例按需装（install_pkg_tools，见 FAKE_PKG）。

假 herdr：按同目录的 herdr-state.json 返回 JSON 和屏幕内容，每次调用记进 herdr-calls.log，不连任何 server。
  - agent list / get / read：state["agents"][名字] = {status, cwd, seq（state_change_seq，默认 0）,
    screen | screens（每读一次往后翻一屏）, grow（每读一次多一行输出）, agent（herdr 的 agent 字段 claude / codex，
    agent list / get 都输出，不设就不输出）, read_fail（agent read 报错退出，模拟读屏失败）, pane_id / workspace_id /
    foreground_cwd / focused（设了 agent list / get 就输出）, session（设了就输出 agent_session，value 是它；
    session_after: N 时这个 agent 被 agent get 满 N 次才开始输出——模拟 Claude Code 处理完启动弹框、过一会儿会话才开始）}
  - 背后有真进程组的 agent（release 用）：agent 里设 pgid（用例自己起的进程组）。每次调用先看一遍：进程组没了的 agent
    当它退出了——从 agents 里删掉（名字清掉），它的 pane_id 进 state["shells"]（pane 回到 shell）。
    pane process-info --pane P：P 里有带 pgid 的 agent 时 foreground_process_group_id 是它的 pgid、foreground_processes 是
    它的 procs（不设就是一个 argv0 为宿主名的组长）、shell_pid 是 1；state["pane_procs"][P] = {pgid, procs} 时照它返回（pane 里
    在跑别的程序）；P 是已知的 pane（panes、shells、某个 agent 的 pane_id）时是回到 shell 的样子（前台进程组等于 shell_pid）；
    不认识的 P 报 pane_not_found。pane list 不带 --workspace：上面这些已知的 pane
  - state["fail"]["<前两个词>"] = {code, message}：这条子命令直接报这个错（模拟 herdr 一时连不上、旧版没有这个命令），
    如 state["fail"]["pane process-info"]
  - worktree list / create / open / remove：create 真的 `git worktree add -b <分支> <路径> <base>`，路径在
    state["worktree_root"] 下；list 带 open_workspace_id（记录里 closed 为真时是 null）；remove --workspace W [--force]
    真的 `git worktree remove [--force]`（有改动不带 --force 会被 git 拒，同真的 herdr），删掉记录、关掉 workspace_id 是 W
    的 agent，W 记进 state["removed_workspaces"]
  - pane list：返回固定的假 ID，state["pane_info"][pane] 里写的（cwd、workspace_id、agent）并进那一条；workspace list：
    state["workspaces"]（默认空列表）；status：server 在运行
  - server 没开（drover start 用）：state["server"] = "stopped" 时 status 报 not running，别的命令都报 server_not_running
    （同真的 herdr）。裸 herdr（不带参数）每次往 state["attaches"] 记一条 {cwd, tty, size, started_server}，往
    state["launches"] 记一条 {exe（被执行的那个路径）, path（拿到的 PATH）}，两个列表一一对应：server 没开就
    把它开起来（state["on_server_start"] 并进 state：恢复出来的 workspace / pane / agent），然后像真的界面进程一样开着，
    到终端关掉才退出；state["server_start_fail"] 为真时开不起来、退出码 1。server 开着时打印一行 FAKE-HERDR-UI 就退出。
  - workspace create [--cwd D] [--label L] [--focus|--no-focus]：workspaces 里加一个（没给 label 用目录名），根 pane 是一个
    shell，参数记进 state["workspace_creates"]；agent focus <名字或 pane> / workspace focus <id>：记进 state["focus"]
  - pane read <pane>：打印 state["pane_output"][pane]（pane 里最近的输出，没设就是空的）
  - 按 pane 登记的 agent（main-register 用）：state["panes"][pane_id] = {name（没有 = 没名字）, workspace_id, agent,
    session（agent_session.value，没有就不输出）, present（False = herdr 里还没有这个 agent）, pending（每次 agent get
    之前先弹出一项 update 进记录，模拟 /clear 后 herdr 过一会儿才换 session、清名字）, cwd / foreground_cwd（设了才输出）}。
    agent list 同时列出它们，agent get <pane 或名字> 查得到，agent rename <pane> <名字> 改 name（名字被别的 agent 占着时报错）
  - pane report-agent-session <pane> --source S --agent K --agent-session-id ID --seq N -- <续命令>（drover 报续命令用），同真的
    herdr 0.9.5（src/app/api/panes.rs:1599-1700、src/agent_resume.rs:58-89）：续命令不合格（空、超过 64 个参数或 8KiB、带单引号
    或控制字符、第一个不是裸命令名）报 invalid_resume_argv；pane 里没有 agent（agents 里没有、state["panes"] 里也没有在的）报
    resume_not_accepted；seq 不比这个 agent 上次收的大、报的会话不是它现在的会话（agent_session）、source 不是 herdr:<它的宿主>
    时静默丢掉、照样成功。收下的记进这个 agent（或 state["panes"] 里那一条）的 resume_argv（agent 退出、被重新 start 时跟着没了，
    同真的 herdr 清掉续命令）；每次调用（收没收）都记进
    state["resume_reports"]（pane、source、agent、session、seq、argv、applied）。成功时 stdout 为空（同真的）
  - pane get / split / run / close（board --pane / --tab 用）：pane get <id> 返回 state["panes"][id] 的 pane_id、tab_id、
    workspace_id、scroll.viewport_rows（rows，默认 50），不在 panes 里报 pane_not_found；pane split --pane <id> 在同一个 tab
    里加一个没有 agent 的 pane（present: False，id 是 <workspace>:p<序号>）；pane run <id> <命令> 记进 state["pane_runs"]
    （pane 不存在时报错，state["pane_run_fail"] 为真时也报错）；pane send-keys <id> <键>... 记进 state["pane_keys"]（pane 不存在
    时报错）；pane close <id> 删掉它、记进 state["pane_closes"]。
    panes 里写了 tab_id 的，agent list 也带上 tab_id
  - tab（board --tab 用）：tab create --workspace W 记进 state["tabs"]（workspace_id、label、focus：带没带 --focus），
    新 tab 的根 pane 记进 panes；第一个返回 W:t2 / W:p2，之后序号往后排（不复用）。tab get / rename / close <id>（不在 tabs 里
    报 tab_not_found；close 连它的 pane 一起删），tab focus <id> 记进 state["tab_focus"]
  - plugin list --json [--plugin ID]：state["plugins"]；plugin action invoke <id> --plugin ID：记一条插件日志（stdout 取
    state["action_stdout"][id]，默认 "<id> (fake)"）后返回 ok（state["plugin_action_fail"] 为真时报错）；pair-feishu 时
    state["pair_flag_file"] 设了就写这个文件（模拟用户扫码确认）；plugin log list --plugin ID --limit N：最近 N 条插件日志，
    state["action_running_polls"] = N 时新动作的条目前 N 次查询显示成 status: running、没有 stdout（和真的 herdr 一样：
    动作跑完才写输出），state["action_never_finishes"] 为真时一直是 running；
    plugin config-dir ID：建 state["plugin_config_dir"] 并打印它（和真的一样会建目录）
  - 起 agent（agent-start / orch-start 用）：agent start <名> --pane P -- <参数> 把 state["starting"][名] 挪进 agents
    （记下 pane_id 和 args，starting 里没有就报错；--kind claude 的没写 session 时给一个 fake-session-<名>（装了状态 hook 的
    样子），写 session: "" 就是没有；P 从 state["shells"] 里拿掉；返回里带 agent list 那些字段）。慢启动（drover start 用）：
    spec 里 takes: N 是等 N 秒才返回；有 times_out 是等到上限程序也没起来——报 timeout（同真的 herdr：名字不留、敲进去的
    启动命令不管），值是 {pgid, procs} 时那条命令还在 P 里跑（记进 state["pane_procs"][P]），值是 null 时 P 已经回到 shell；
    agent send-keys <名> <键> 把键记进这个 agent 的 keys，按到现在的整串
    （空格连起来，如 "down enter"）命中 on_keys 里的键时把对应的值合进 agent（换 screen / status；gone 为真表示 agent 退出了，
    删掉）；agent wait 直接返回当前状态；agent prompt <名> <文字> 记进 state["prompts"]、agent 变 working——agent 里
    stall_prompts: N 时接下来 N 次不提交：文字记进这个 agent 的 pending_input（留在输入框里的样子）、报
    agent_prompt_stalled、状态不变，之后 agent send-keys <名> enter 才把它提交（记进 prompts、变 working）；
    tab create 见上面的 tab
  - 其他子命令一律报错退出（误用一眼能看出来）
假测试工具：按调用名（vitest / tsc / eslint / pytest / vite）打印对应格式的输出，失败条目读当前目录的 fake-<工具>.json，
调用（工具名、参数、cwd）记进 tool-calls.log。vitest / pytest / eslint 的参数里带文件时只报这些文件里的失败
（基线子集、vitest 的单独重跑）。tsc 不看参数。vite（vite build）打构建输出，退出码取 spec 的 exit。
vitest related <文件…>：spec["related"] 是 {源文件: [测试文件]}（假的导入图），点名的测试文件直接算上，按选中的测试文件跑；
一个都没选中时打 "No test files found"、退出码 0（related 默认 passWithNoTests）。
spec 里有 output 时原样回放（真实工具的输出样例），退出码取 exit（默认 0）；带 sleep 的先睡这么多秒，再重读一次 spec
（真工具边跑边读文件：跑的过程中目录被删了就读不到、报错退出）。
vitest 的失败条目：{file, test, kind, flaky?, errors?}。kind 见 VITEST_KINDS（assert / timeout / suite / file / file-timeout）；
flaky 的只在整套跑时失败、点名文件时通过（偶发，和 kind 无关）；errors: 2 是一条用例两个 error（同名的两行 FAIL）。
另有 unhandled（汇总里 N 个未处理错误，没有 FAIL 行；只在整套跑时出现）、rerun_no_tests（点名文件时 "No test files found"、
退出码 0）、rerun_skip（点了名也不跑的文件：--shard 把点名的文件筛掉一部分的样子）。
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Optional

GITCONFIG = """[user]
\tname = drover selftest
\temail = selftest@example.invalid
[init]
\tdefaultBranch = main
[commit]
\tgpgsign = false
[advice]
\tdetachedHead = false
"""

FAKE_HERDR = r'''#!{python}
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "herdr-state.json"
args = sys.argv[1:]
with (HERE / "herdr-calls.log").open("a") as f:
    f.write(json.dumps(args) + "\n")
state = json.loads(STATE.read_text()) if STATE.exists() else {}


def save():
    tmp = STATE.with_name(STATE.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    os.replace(tmp, STATE)


def ok(result):
    print(json.dumps({"id": "fake", "result": result}, ensure_ascii=False))
    sys.exit(0)


def fail(code, message):
    print(json.dumps({"error": {"code": code, "message": message}}), file=sys.stderr)
    sys.exit(1)


def opt(name, default=None):
    if name in args and args.index(name) + 1 < len(args):
        return args[args.index(name) + 1]
    return default


def attach_ui():
    """裸 herdr：server 没开先开，再接界面。"""
    tty = sys.stdin.isatty() and sys.stdout.isatty()
    attach = {"cwd": os.getcwd(), "tty": tty, "size": list(os.get_terminal_size(sys.stdout.fileno())) if tty else None,
              "started_server": state.get("server", "running") != "running" and not state.get("server_start_fail")}
    state.setdefault("attaches", []).append(attach)
    state.setdefault("launches", []).append({"exe": sys.argv[0], "path": os.environ.get("PATH", "")})
    if state.get("server", "running") == "running":
        save()
        print("FAKE-HERDR-UI focus=%s" % state.get("focus"))
        sys.exit(0)
    if not attach["started_server"]:
        save()
        print("fake herdr: server failed to start", file=sys.stderr)
        sys.exit(1)
    state["server"] = "running"
    state.update(state.pop("on_server_start", {}))
    save()
    signal.alarm(30)  # 没人关终端也不一直挂着
    try:
        while sys.stdin.buffer.read(1):
            pass
    except OSError:
        pass
    sys.exit(0)


if not args:
    attach_ui()
if state.get("server", "running") != "running":
    if args == ["status"]:
        print("server:\n  status: not running")
        sys.exit(0)
    fail("server_not_running", "no herdr server is running at fake/herdr.sock; run `herdr` to start or attach it")
agents = state.setdefault("agents", {})
worktrees = state.setdefault("worktrees", [])
panes = state.setdefault("panes", {})
shells = state.setdefault("shells", [])
cmd = args[:2]


def group_alive(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# 背后有真进程组（pgid）的 agent：进程组没了就是 agent 退出了——名字清掉，它的 pane 回到 shell（同真的 herdr）。
for gone in [n for n, a in agents.items() if a.get("pgid") and not group_alive(a["pgid"])]:
    shells.append(agents.pop(gone).get("pane_id"))
    save()
inject = state.get("fail", {}).get(" ".join(cmd))
if inject:
    fail(inject.get("code", "injected"), inject.get("message", "fake herdr: injected failure"))


def agent_view(name, a):
    rec = {"name": name, "agent_status": a.get("status", "unknown"), "cwd": a.get("cwd", ""),
           "state_change_seq": a.get("seq", 0)}
    for key in ("agent", "pane_id", "workspace_id", "foreground_cwd", "focused"):
        if key in a:
            rec[key] = a[key]
    if a.get("session") and a.get("gets", 0) >= a.get("session_after", 0):
        rec["agent_session"] = {"agent": a.get("agent", "claude"), "kind": "id",
                                "source": "herdr:" + a.get("agent", "claude"), "value": a["session"]}
    return rec


def pane_record(pane_id, p):
    rec = {"pane_id": pane_id, "workspace_id": p.get("workspace_id", pane_id.split(":")[0]),
           "agent": p.get("agent", "claude"), "agent_status": p.get("status", "idle")}
    if p.get("name"):
        rec["name"] = p["name"]
    if p.get("tab_id"):
        rec["tab_id"] = p["tab_id"]
    for key in ("cwd", "foreground_cwd"):
        if p.get(key):
            rec[key] = p[key]
    if p.get("session"):
        rec["agent_session"] = {"agent": rec["agent"], "kind": "id", "source": "herdr:" + rec["agent"],
                                "value": p["session"]}
    return rec


def find_pane(target):
    if target in panes:
        return target
    return next((k for k, p in panes.items() if p.get("name") == target and p.get("present", True)), None)


if cmd == ["agent", "list"]:
    ok({"agents": [agent_view(n, a) for n, a in agents.items()]
                  + [pane_record(k, p) for k, p in panes.items() if p.get("present", True)]})
if cmd == ["agent", "get"] and len(args) >= 3 and args[2] not in agents and find_pane(args[2]):
    key = find_pane(args[2])
    p = panes[key]
    if p.get("pending"):
        p.update(p["pending"].pop(0))
        save()
    if not p.get("present", True):
        fail("agent_not_found", "agent target %s not found" % args[2])
    ok({"agent": pane_record(key, p), "type": "agent_info"})
if cmd == ["agent", "rename"]:
    key = find_pane(args[2]) if len(args) >= 4 else None
    if key is None or not panes[key].get("present", True):
        fail("agent_not_found", "fake herdr: no agent in that pane")
    new = args[3]
    if new in agents or any(p.get("name") == new and k != key for k, p in panes.items()):
        fail("agent_name_taken", "fake herdr: name already used")
    panes[key]["name"] = new
    save()
    ok({"agent": pane_record(key, panes[key]), "type": "agent_info"})
if cmd == ["plugin", "list"]:
    want = opt("--plugin")
    ok({"plugins": [p for p in state.get("plugins", []) if want is None or p.get("plugin_id") == want],
        "type": "plugin_list"})
if args[:3] == ["plugin", "action", "invoke"]:
    if state.get("plugin_action_fail"):
        fail("plugin_action_failed", "fake herdr: action failed")
    action = args[3] if len(args) > 3 else ""
    now = int(time.time() * 1000)
    state.setdefault("plugin_logs", []).append({
        "log_id": "plugin-log-%d" % len(state["plugin_logs"]), "plugin_id": opt("--plugin"), "action_id": action,
        "command": ["/bin/bash", "bin/run-node.sh", "src/actions/%s.mjs" % action],
        "started_unix_ms": now, "finished_unix_ms": now, "status": "succeeded", "exit_code": 0,
        "stdout": state.get("action_stdout", {}).get(action, action + " (fake)\n"), "stderr": "",
        "_running": state.get("action_running_polls", 0)})
    if action == "pair-feishu" and state.get("pair_flag_file"):
        Path(state["pair_flag_file"]).write_text("paired\n")  # 模拟用户扫码确认
    save()
    ok({"type": "ok", "action_id": action})
if args[:3] == ["plugin", "log", "list"]:
    # 和真的 herdr 一样：动作没跑完时条目是 status: running，没有 stdout / stderr / exit_code / finished_unix_ms。
    shown = []
    for entry in state.get("plugin_logs", [])[-int(opt("--limit", "50")):]:
        running = entry.get("_running", 0)
        if running or state.get("action_never_finishes"):
            shown.append({k: v for k, v in entry.items()
                          if k not in ("_running", "stdout", "stderr", "exit_code", "finished_unix_ms")}
                         | {"status": "running"})
            entry["_running"] = max(0, running - 1)
        else:
            shown.append({k: v for k, v in entry.items() if k != "_running"})
    save()
    ok({"logs": shown, "type": "plugin_log_list"})
if cmd == ["plugin", "config-dir"]:
    folder = Path(state["plugin_config_dir"])
    folder.mkdir(parents=True, exist_ok=True)
    print(folder)
    sys.exit(0)
if cmd == ["agent", "get"]:
    if len(args) < 3 or args[2] not in agents:
        fail("agent_not_found", "fake herdr: no such agent")
    if "session_after" in agents[args[2]]:
        agents[args[2]]["gets"] = agents[args[2]].get("gets", 0) + 1
        save()
    ok({"agent": agent_view(args[2], agents[args[2]])})
if cmd == ["agent", "read"]:
    if len(args) < 3 or args[2] not in agents:
        fail("agent_not_found", "fake herdr: no such agent")
    a = agents[args[2]]
    if a.get("read_fail"):
        fail("read_failed", "fake herdr: read failed")
    reads = a.get("reads", 0)
    screens = a.get("screens")
    text = screens[min(reads, len(screens) - 1)] if screens else a.get("screen", "")
    if a.get("grow"):
        text += "\n" + "\n".join("• Edited " + "x" * (i + 1) for i in range(reads + 1))
    a["reads"] = reads + 1
    save()
    print("\n".join(text.splitlines()[-int(opt("--lines", "40")):]))
    sys.exit(0)
if cmd == ["agent", "start"]:
    name = args[2] if len(args) > 2 else ""
    spec = state.get("starting", {}).pop(name, None)
    if spec is None:
        fail("agent_start_failed", "fake herdr: nothing in state.starting for " + name)
    time.sleep(spec.pop("takes", 0))
    if "times_out" in spec:
        if spec["times_out"]:
            state.setdefault("pane_procs", {})[opt("--pane")] = spec["times_out"]
        save()
        fail("timeout", "timed out waiting for agent startup")
    agents[name] = dict(spec, pane_id=opt("--pane"), args=args[args.index("--") + 1:] if "--" in args else [])
    if opt("--kind") == "claude":  # 装了状态 hook 的 claude 一开始会话 herdr 就有会话 ID；没装的样子：spec 里写 session: ""
        agents[name].setdefault("session", "fake-session-" + name)
    if opt("--pane") in shells:
        shells.remove(opt("--pane"))
    save()
    ok({"agent": agent_view(name, agents[name]), "type": "agent_started"})
if cmd in (["agent", "send-keys"], ["agent", "wait"], ["agent", "prompt"]) and (len(args) < 3 or args[2] not in agents):
    fail("agent_not_found", "fake herdr: no such agent")
if cmd == ["agent", "send-keys"]:
    a = agents[args[2]]
    a["keys"] = a.get("keys", []) + args[3:]
    update = a.get("on_keys", {}).get(" ".join(a["keys"]))
    if update and update.get("gone"):
        del agents[args[2]]
    elif update:
        a.update(update)
    if args[3:] == ["enter"] and a.get("pending_input"):  # 输入框里留着没提交的话：回车把它提交了
        state.setdefault("prompts", []).append([args[2], a.pop("pending_input")])
        a.update(status="working", seq=a.get("seq", 0) + 1)
    save()
    ok({"type": "ok"})
if cmd == ["agent", "wait"]:
    ok({"agent": {"name": args[2], "agent_status": agents[args[2]].get("status", "unknown")}})
if cmd == ["agent", "prompt"]:
    a = agents[args[2]]
    if a.get("stall_prompts", 0) > 0:  # 话打进了输入框、回车没提交（Claude Code 会话刚开始时实测有过）
        a.update(stall_prompts=a["stall_prompts"] - 1, pending_input=args[3])
        save()
        fail("agent_prompt_stalled", "agent prompt produced no observed working or blocked state within 5000 ms; "
                                     "current status is " + a.get("status", "idle"))
    state.setdefault("prompts", []).append([args[2], args[3]])
    agents[args[2]]["status"] = "working"
    save()
    ok({"agent": {"name": args[2], "agent_status": "working"}, "type": "agent_prompted"})
if cmd == ["tab", "create"]:
    # 第一个是 W:t2 / W:p2（orch-start 的用例按这个写），之后按序号往后排（关掉的 ID 不复用，同真的 herdr）。新 tab 和它的
    # pane 记进 tabs / panes（pane 没有 agent：present False，agent list 不列）。
    ws = opt("--workspace")
    tabs = state.setdefault("tabs", {})
    seq = state.setdefault("tab_seq", {})
    n = seq[ws] = seq.get(ws, 1) + 1
    tab_id, pane_id = "%s:t%d" % (ws, n), "%s:p%d" % (ws, n)
    tabs[tab_id] = {"workspace_id": ws, "label": opt("--label"), "focus": "--focus" in args}
    panes[pane_id] = {"tab_id": tab_id, "workspace_id": ws, "present": False}
    save()
    ok({"root_pane": {"pane_id": pane_id}, "tab": {"tab_id": tab_id}})
if args[:2] == ["tab", "focus"]:
    state.setdefault("tab_focus", []).append(args[2])
    save()
    ok({"type": "ok"})
if args[:2] in (["tab", "get"], ["tab", "rename"], ["tab", "close"]):
    tabs = state.setdefault("tabs", {})
    if len(args) < 3 or args[2] not in tabs:
        fail("tab_not_found", "fake herdr: no such tab")
    if args[1] == "rename":
        tabs[args[2]]["label"] = args[3]
    elif args[1] == "close":
        del tabs[args[2]]
        for k in [k for k, p in panes.items() if p.get("tab_id") == args[2]]:
            del panes[k]
    save()
    ok({"tab": dict(tabs.get(args[2], {}), tab_id=args[2]), "type": "tab_info"})
if cmd == ["worktree", "list"]:
    # 和真的 herdr 一样带 open_workspace_id（workspace 没开的，closed 为真，写成 null）
    repo = os.path.realpath(opt("--cwd", "."))
    ok({"worktrees": [dict(w, open_workspace_id=None if w.get("closed") else w["workspace_id"])
                      for w in worktrees if w["repo"] == repo]})
if cmd == ["worktree", "remove"]:
    # 真的 herdr：跑 git worktree remove（有改动的要 --force，不删分支），关掉 workspace 和里面的 agent
    ws = opt("--workspace")
    w = next((w for w in worktrees if w["workspace_id"] == ws and not w.get("closed")), None)
    if w is None:
        fail("workspace_not_found", "fake herdr: no open worktree workspace " + str(ws))
    p = subprocess.run(["git", "-C", w["repo"], "worktree", "remove", *(["--force"] if "--force" in args else []),
                        w["path"]], capture_output=True, text=True)
    if p.returncode != 0:
        fail("git_worktree_remove_failed", p.stderr.strip())
    worktrees.remove(w)
    for name in [n for n, a in agents.items() if a.get("workspace_id") == ws]:
        del agents[name]
    state.setdefault("removed_workspaces", []).append(ws)
    save()
    ok({"type": "worktree_removed", "workspace_id": ws, "forced": "--force" in args})
if cmd == ["worktree", "create"]:
    repo = os.path.realpath(opt("--cwd", "."))
    branch = opt("--branch")
    path = opt("--path") or str(Path(state["worktree_root"]) / Path(repo).name / branch.replace("/", "-"))
    p = subprocess.run(["git", "-C", repo, "worktree", "add", "-q", "-b", branch, path, opt("--base", "HEAD")],
                       capture_output=True, text=True)
    if p.returncode != 0:
        fail("git_worktree_add_failed", p.stderr.strip())
    w = {"repo": repo, "branch": branch, "path": path, "workspace_id": "w%d" % (len(worktrees) + 1),
         "label": opt("--label")}
    worktrees.append(w)
    save()
    ok({"workspace": {"workspace_id": w["workspace_id"], "label": w["label"]}, "worktree": w})
if cmd == ["worktree", "open"]:
    repo = os.path.realpath(opt("--cwd", "."))
    for w in worktrees:
        if w["repo"] == repo and w["branch"] == opt("--branch"):
            ok({"workspace": {"workspace_id": w["workspace_id"], "label": w["label"]}, "worktree": w})
    fail("worktree_not_found", "fake herdr: no such worktree")
if cmd == ["pane", "list"] and opt("--workspace") is None:
    ok({"panes": [dict(state.get("pane_info", {}).get(p, {}), pane_id=p) for p in dict.fromkeys(
        [*panes, *shells, *[a["pane_id"] for a in agents.values() if a.get("pane_id")]])], "type": "pane_list"})
if cmd == ["pane", "list"]:
    ok({"panes": [{"pane_id": "%s:p1" % opt("--workspace"), "workspace_id": opt("--workspace")}]})
if cmd == ["pane", "read"]:  # pane 里最近的输出（起 agent 失败时 drover 带进报错）：state["pane_output"][pane]，没设是空的
    print(state.get("pane_output", {}).get(args[2] if len(args) > 2 else "", ""))
    sys.exit(0)
if cmd == ["pane", "process-info"]:
    pane = opt("--pane")
    owner = next((a for a in agents.values() if a.get("pane_id") == pane and a.get("pgid")), None)
    forced = state.get("pane_procs", {}).get(pane)
    if forced or owner:
        group = forced or {"pgid": owner["pgid"], "procs": owner.get("procs") or [
            {"pid": owner["pgid"], "argv0": owner.get("agent", "claude"), "name": owner.get("agent", "claude")}]}
        ok({"process_info": {"pane_id": pane, "shell_pid": 1, "foreground_process_group_id": group["pgid"],
                             "foreground_processes": group["procs"]}, "type": "pane_process_info"})
    if pane in panes or pane in shells or any(a.get("pane_id") == pane for a in agents.values()):
        ok({"process_info": {"pane_id": pane, "shell_pid": 1, "foreground_process_group_id": 1,
                             "foreground_processes": [{"pid": 1, "argv0": "-zsh", "name": "zsh"}]},
            "type": "pane_process_info"})
    fail("pane_not_found", "pane not found")


def resume_argv_problem(argv):
    if not argv:
        return "must not be empty"
    if len(argv) > 64:
        return "allows at most 64 arguments"
    if sum(len(x) for x in argv) > 8192:
        return "allows at most 8192 bytes"
    if any(ord(c) < 32 or ord(c) == 127 for x in argv for c in x):
        return "must not contain control characters"
    if any("'" in x for x in argv):
        return "must not contain apostrophes"
    if not re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*", argv[0]):
        return "must start with a plain command name, not a path"
    return None


if cmd == ["pane", "report-agent-session"]:
    pane = args[2] if len(args) > 2 else ""
    argv = args[args.index("--") + 1:] if "--" in args else None
    problem = resume_argv_problem(argv) if argv is not None else None
    if problem:
        fail("invalid_resume_argv", "resume_argv " + problem)
    owner = next((n for n, a in agents.items() if a.get("pane_id") == pane), None)
    if owner is not None:
        a = agents[owner]
        current = agent_view(owner, a).get("agent_session", {}).get("value")
    elif pane in panes and panes[pane].get("present", True):  # 按 pane 登记的（可以没名字）
        a = panes[pane]
        current = pane_record(pane, a).get("agent_session", {}).get("value")
    else:
        fail("resume_not_accepted", "resume_argv requires the reporter to hold the pane; "
                                    "report its state with pane.report_agent first")
    seq = int(opt("--seq", "0"))
    newer = seq > a.get("report_seq", -1)
    kind = a.get("agent", "claude")
    applied = (newer and opt("--agent-session-id") == current and (opt("--source"), opt("--agent")) == ("herdr:" + kind, kind))
    if newer:
        a["report_seq"] = seq
    if applied and argv is not None:
        a["resume_argv"] = argv
    state.setdefault("resume_reports", []).append({
        "pane": pane, "source": opt("--source"), "agent": opt("--agent"), "session": opt("--agent-session-id"),
        "seq": seq, "argv": argv, "applied": applied})
    save()
    sys.exit(0)


def pane_view(pane_id):
    p = panes[pane_id]
    return {"pane_id": pane_id, "tab_id": p.get("tab_id"), "workspace_id": p.get("workspace_id", pane_id.split(":")[0]),
            "scroll": {"viewport_rows": p.get("rows", 50)}}


if cmd == ["pane", "get"]:
    if len(args) < 3 or args[2] not in panes:
        fail("pane_not_found", "fake herdr: no such pane")
    ok({"pane": pane_view(args[2]), "type": "pane_info"})
if cmd == ["pane", "split"]:
    target = opt("--pane")
    if target not in panes:
        fail("pane_not_found", "fake herdr: no such pane")
    ws = panes[target].get("workspace_id", target.split(":")[0])
    new = "%s:p%d" % (ws, 100 + len(panes))
    panes[new] = {"tab_id": panes[target].get("tab_id"), "workspace_id": ws, "present": False, "rows": 10}
    save()
    ok({"pane": pane_view(new), "type": "pane_info"})
if cmd == ["pane", "run"]:
    if len(args) < 4 or args[2] not in panes:
        fail("pane_not_found", "fake herdr: no such pane")
    if state.get("pane_run_fail"):
        fail("pane_run_failed", "fake herdr: pane run failed")
    state.setdefault("pane_runs", []).append([args[2], args[3]])
    save()
    ok({"type": "ok"})
if cmd == ["pane", "send-keys"]:
    if len(args) < 4 or args[2] not in panes:
        fail("pane_not_found", "fake herdr: no such pane")
    state.setdefault("pane_keys", []).append(args[2:])
    save()
    ok({"type": "ok"})
if cmd == ["pane", "close"]:
    if len(args) < 3 or args[2] not in panes:
        fail("pane_not_found", "fake herdr: no such pane")
    del panes[args[2]]
    state.setdefault("pane_closes", []).append(args[2])
    save()
    ok({"type": "ok"})
if cmd == ["workspace", "list"]:
    ok({"workspaces": state.get("workspaces", [])})
if cmd == ["workspace", "create"]:
    spaces = state.setdefault("workspaces", [])
    ws = "w%d" % (100 + len(spaces))
    cwd = opt("--cwd", os.getcwd())
    space = {"workspace_id": ws, "label": opt("--label") or os.path.basename(cwd), "focused": "--focus" in args}
    spaces.append(space)
    shells.append(ws + ":p1")
    state.setdefault("pane_info", {})[ws + ":p1"] = {"cwd": cwd, "workspace_id": ws}
    state.setdefault("workspace_creates", []).append(args[2:])
    if space["focused"]:
        state["focus"] = ws
    save()
    ok({"workspace": space, "tab": {"tab_id": ws + ":t1"}, "root_pane": {"pane_id": ws + ":p1"},
        "type": "workspace_created"})
if cmd == ["agent", "focus"]:
    if len(args) < 3 or (args[2] not in agents and not find_pane(args[2])):
        fail("agent_not_found", "agent target %s not found" % " ".join(args[2:]))
    state["focus"] = args[2]
    save()
    ok({"type": "agent_focused"})
if cmd == ["workspace", "focus"] and len(args) > 2:
    state["focus"] = args[2]
    save()
    ok({"type": "workspace_focused"})
if args == ["status"]:  # preflight 只看 server 的 status 行
    print("server:\n  status: running")
    sys.exit(0)
fail("unsupported", "fake herdr: unsupported command: " + " ".join(args))
'''

FAKE_TOOL = r'''#!{python}
import json
import os
import re
import sys
import time
from pathlib import Path

TOOL = Path(sys.argv[0]).name
args = sys.argv[1:]
with (Path(__file__).resolve().parent / "tool-calls.log").open("a") as f:
    f.write(json.dumps({"tool": TOOL, "args": args, "cwd": os.getcwd()}) + "\n")
spec_file = Path("fake-%s.json" % TOOL)
spec = json.loads(spec_file.read_text()) if spec_file.exists() else {}
TEST_FILE_RE = re.compile(r"\.(test|spec)\.[cm]?[jt]sx?$")
if "output" in spec:
    if spec.get("sleep"):
        time.sleep(spec["sleep"])
        spec = json.loads(spec_file.read_text())
    sys.stdout.write(spec["output"])
    sys.exit(spec.get("exit", 0))


# 失败的 kind → (哪一节, 报错的第一行)。套件一节：整个文件失败（file：import 时抛错；file-timeout：文件顶层的 beforeAll
# 超时，FAIL 行带 "[ 文件 ]"）和 describe 级失败（suite：beforeAll 抛错，FAIL 行是 "文件 > describe 名"、不带方括号）；
# 用例一节：assert、timeout。报错文字照 vitest 4.1.7 的真实输出（selftest_vitest_samples.py）。
VITEST_KINDS = {"assert": ("tests", "AssertionError: expected 1 to be 2 // Object.is equality"),
                "timeout": ("tests", "Error: Test timed out in 5000ms."),
                "suite": ("suites", "Error: setup exploded"),
                "file": ("suites", "Error: import exploded"),
                "file-timeout": ("suites", "Error: Hook timed out in 10000ms.")}


def state_line(title, items, total):
    """汇总行："     Tests  1 failed | 10 passed | 2 skipped (13)"，为 0 的项不打（vitest 的 getStateString）。"""
    body = " | ".join("%d %s" % (n, word) for word, n in items if n)
    return "%s  %s (%d)" % (title.rjust(11), body, total)


def vitest():
    """照 vitest 4.1.7 在 AI agent 里跑时的结构打印（见 selftest_vitest_samples.py）：只列失败的文件；"Failed Suites N" 一节在前、"Failed Tests N" 一节
    在后，每个 error 一行 FAIL、一段报错、一条分隔线 [i/总 error 数]（一条失败带 errors: 2 就是同名的两行 FAIL）；最后是汇总行。"""
    picked = [a for a in args if TEST_FILE_RE.search(a)]
    if args[:1] == ["related"]:  # vitest related <源文件或测试文件…>：按 spec["related"]（源文件 → 测试文件）当导入图选测试
        targets = [os.path.relpath(a) if os.path.isabs(a) else a for a in args[1:] if not a.startswith("-")]
        picked = sorted({t for t in targets if TEST_FILE_RE.search(t)}
                        | {test for t in targets for test in spec.get("related", {}).get(t, [])})
        if not picked:  # related 默认 passWithNoTests：一个都没选中时退出码 0（vitest 4.1.7 的输出）
            print(" RUN  v4.1.7 %s\n\nNo test files found, exiting with code 0\n" % os.getcwd())
            return 0
    if picked and spec.get("rerun_no_tests"):  # 点名的文件一个都没匹配上，命令又带 passWithNoTests（vitest 4.1.11 的样子）
        print(" RUN  v4.1.11 %s\n\nNo test files found, exiting with code 0\n" % os.getcwd())
        return 0
    failures = spec.get("failures", [])
    if picked:  # 只跑点名的文件（基线子集、单独重跑）：flaky 的失败只在整套里出现；rerun_skip 里的点了名也不跑（--shard 的样子）
        files = [f for f in picked if f not in spec.get("rerun_skip", [])]
        failures = [f for f in failures if f["file"] in files and not f.get("flaky")]
    else:
        files = sorted({f["file"] for f in failures} | set(spec.get("passing_files", ["src/ok.test.ts"])))
    prefix = spec.get("path_prefix", "")
    # project_labels 模拟配了 test.projects（.ts 在 project "ts"、.tsx 在 "tsx"）的 vitest 4：plain 是不带颜色的 "|ts| "，
    # color 是带 ANSI 的色块（FAIL 行、横幅按 vitest 4.1.7 的原样着色，分隔线按它的源码 c.red(c.dim(…))）；不写就是没有 projects 的输出。
    labels = spec.get("project_labels")
    color = labels == "color"

    def label(path):
        name = "tsx" if path.endswith("x") else "ts"
        return {"plain": "|%s| " % name, "color": "\x1b[30m\x1b[43m %s \x1b[49m\x1b[39m " % name}.get(labels, "")

    def banner(text, left):
        dashes = ("⎯" * left, "⎯" * 7)
        if color:
            return "\x1b[31m%s\x1b[39m\x1b[1m\x1b[41m %s \x1b[49m\x1b[22m\x1b[31m%s\x1b[39m" % (dashes[0], text, dashes[1])
        return "%s %s %s" % (dashes[0], text, dashes[1])

    fail_head = "\x1b[41m\x1b[1m FAIL \x1b[22m\x1b[49m " if color else " FAIL  "
    sep = "\x1b[2m > \x1b[22m" if color else " > "
    sections = {"suites": [], "tests": []}
    for f in failures:
        sections[VITEST_KINDS[f.get("kind", "assert")][0]].append(f)
    failed_files = sorted({f["file"] for f in failures})
    out = [("\x1b[1m\x1b[30m\x1b[46m RUN \x1b[49m\x1b[39m\x1b[22m \x1b[36mv4.1.7 \x1b[39m" if color else " RUN  v4.1.7 ")
           + os.getcwd(), ""]
    out += [" ❯ %s%s%s (2 tests | 1 failed) 3ms" % (label(f), prefix, f) for f in failed_files]
    total_errors = sum(f.get("errors", 1) for f in failures)
    done = 0
    for name, title, left in (("suites", "Failed Suites", 6), ("tests", "Failed Tests", 7)):
        if sections[name]:
            out += ["", banner("%s %d" % (title, len(sections[name])), left)]
        for f in sections[name]:
            path = prefix + f["file"]
            kind = f.get("kind", "assert")
            if kind in ("file", "file-timeout"):
                name_part = ("\x1b[2m [ %s ]\x1b[22m" if color else " [ %s ]") % path
            else:
                name_part = sep + sep.join(f["test"].split(" > "))
            for _ in range(f.get("errors", 1)):
                done += 1
                divider = "⎯" * 23 + "[%d/%d]⎯" % (done, total_errors)
                out += ["", fail_head + label(f["file"]) + path + name_part, VITEST_KINDS[kind][1], " ❯ %s:3:5" % path, "",
                        "\x1b[31m\x1b[2m%s\x1b[22m\x1b[39m" % divider if color else divider]
    unhandled = 0 if picked else spec.get("unhandled", 0)
    plural = "s" if unhandled > 1 else ""
    if unhandled:  # vitest 4.1.7：Unhandled Errors 一节没有 FAIL 行、没有带编号的分隔线，汇总多一行 "Errors  N error(s)"，退出码 1
        out += ["", "⎯⎯⎯⎯⎯⎯ Unhandled Errors ⎯⎯⎯⎯⎯⎯", "",
                "Vitest caught %d unhandled error%s during the test run." % (unhandled, plural),
                "", "⎯⎯⎯⎯ Unhandled Rejection ⎯⎯⎯⎯⎯", "Error: unhandled boom",
                'This error originated in "src/ok.test.ts" test file.', "⎯" * 30]
    n = len(files)
    skipped = 2 * sum(1 for f in sections["suites"] if f.get("kind") != "file")  # 套件失败：它的用例算 skipped
    counts = [("failed", len(sections["tests"])), ("passed", 10), ("skipped", skipped)]
    out += ["", state_line("Test Files", [("failed", len(failed_files)), ("passed", n - len(failed_files))], n),
            state_line("Tests", counts, sum(c for _, c in counts))]
    if unhandled:
        out.append("     Errors  %d error%s" % (unhandled, plural))
    print("\n".join(out))
    return 1 if failures or unhandled else 0


def pytest():
    fails, errors = spec.get("failures", []), spec.get("errors", [])
    picked = [a for a in args if a.endswith(".py") or "::" in a]
    if picked:  # 只跑指定的文件 / node id：只留落在这些文件里的失败
        files = {a.split("::", 1)[0] for a in picked}
        fails = [t for t in fails if t.split("::", 1)[0] in files]
        errors = [t for t in errors if t.split("::", 1)[0] in files]
    out = ["=" * 29 + " test session starts " + "=" * 30, "collected 12 items", ""]
    if fails or errors:
        out.append("=" * 27 + " short test summary info " + "=" * 28)
        out += ["FAILED %s - assert 1 == 2" % t for t in fails]
        out += ["ERROR %s - fixture 'db' not found" % t for t in errors]
    parts = (["%d failed" % len(fails)] if fails else []) + ["10 passed"] + (
        ["%d errors" % len(errors)] if errors else [])
    out.append("=" * 20 + " %s in 0.12s " % ", ".join(parts) + "=" * 20)
    print("\n".join(out))
    return spec.get("exit", 1 if fails or errors else 0)


def tsc():
    fails = spec.get("failures", [])
    for path, code in fails:
        print("%s(3,5): error %s: Type 'string' is not assignable to type 'number'." % (path, code))
    if fails:
        print("\nFound %d errors in %d files." % (len(fails), len({p for p, _ in fails})))
    return 2 if fails else 0


def eslint():
    errors, warnings = spec.get("failures", []), spec.get("warnings", [])
    picked = [a for a in args if not a.startswith("-") and os.path.isfile(a)]  # --ext .ts 的值、目录都不算
    if picked:  # 只查指定的文件
        errors = [e for e in errors if e[0] in picked]
        warnings = [w for w in warnings if w[0] in picked]
    for path in sorted({p for p, _ in errors + warnings}):
        print("\n" + str(Path.cwd() / path))  # eslint 默认打印绝对路径
        for p, rule in errors:
            if p == path:
                print("  3:7  error    'x' is assigned a value but never used  " + rule)
        for p, rule in warnings:
            if p == path:
                print("  5:1  warning  Unexpected console statement            " + rule)
    total = len(errors) + len(warnings)
    if total:
        print("\n✖ %d problems (%d errors, %d warnings)" % (total, len(errors), len(warnings)))
    return 1 if errors else 0


def vite():
    """vite build：打两行构建输出，退出码取 spec 的 exit（默认 0）。"""
    print("vite v6.0.0 building for production...\n✓ built in 12ms")
    return spec.get("exit", 0)


sys.exit({"vitest": vitest, "pytest": pytest, "tsc": tsc, "eslint": eslint, "vite": vite}[TOOL]())
'''

# 假 ssh（按需装，见 install_ssh）：同目录 fake-ssh.json 的 fail 还大于 0 时，打一行 message（ssh 的报错原文）、退出 255，
# fail 减一（模拟偶发的网络失败）；之后把远端命令（git-upload-pack '<路径>' 这类）在本机执行，等于 ssh 到一台装了原版 git
# 的主机。每次调用的参数记进 fake-ssh-calls.log。
FAKE_SSH = r'''#!{python}
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = HERE / "fake-ssh.json"
args = sys.argv[1:]
with (HERE / "fake-ssh-calls.log").open("a") as f:
    f.write(json.dumps(args) + "\n")
spec = json.loads(SPEC.read_text())
if spec["fail"] > 0:
    spec["fail"] -= 1
    SPEC.write_text(json.dumps(spec))
    sys.stderr.write(spec["message"] + "\n")
    sys.exit(255)
while args and args[0].startswith("-"):  # git 给 ssh 的选项：-o SendEnv=GIT_PROTOCOL、-p 端口等
    args = args[2:] if args[0] in ("-o", "-p", "-i", "-F", "-l") else args[1:]
sys.exit(subprocess.call(["sh", "-c", " ".join(args[1:])]))
'''

# 假包管理器 pnpm / npm / uv（按需装，见 install_pkg_tools；deps 的用例用）：每次调用的工具名、参数和 stdin 的样子记进
# pkg-calls.log（stdin：tty 是终端，eof 是马上读到 EOF，open 是没关、读不到东西的管道，data 是有内容，closed 是没有 stdin；
# 只看不读，不会卡住）；同目录 fake-pkg.json 的 fail 里列了这个工具名、或者 fail_args 里有这次调用的某个参数（如 "-e"：
# 只让 uv pip install -e 失败）时打一行错误、退出 1，什么都不建。装出来的样子：
#   pnpm install --dir <wt> …        在 <wt>/node_modules 里写 fake-installed（第几次装的）
#   npm ci --prefix <wt>             和真的 npm ci 一样先删掉已有的 node_modules，再写 fake-installed
#   uv sync --frozen --project <wt>  在 <wt>/.venv 里写 fake-installed（已有的 .venv 不删）
#   uv venv --seed --python <版本> <目录>   建 <目录>/bin/python 和 pyvenv.cfg
#   uv pip freeze --python <解释器>   打印两行固定的包和一行 -e file://<源仓库>（解释器往上三级，源 venv 里可编辑安装的本仓库）；
#   uv pip install 只记日志
FAKE_PKG = r'''#!{python}
import json
import os
import select
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = Path(sys.argv[0]).name
args = sys.argv[1:]


def stdin_state():
    try:
        if os.isatty(0):
            return "tty"
        ready, _, _ = select.select([0], [], [], 0)
    except OSError:
        return "closed"
    if not ready:
        return "open"
    return "eof" if os.read(0, 1) == b"" else "data"


with (HERE / "pkg-calls.log").open("a") as f:
    f.write(json.dumps({"tool": TOOL, "args": args, "stdin": stdin_state()}) + "\n")
spec_file = HERE / "fake-pkg.json"
spec = json.loads(spec_file.read_text()) if spec_file.exists() else {}
if TOOL in spec.get("fail", []) or set(spec.get("fail_args", [])) & set(args):
    sys.stderr.write("fake %s: install failed\n" % TOOL)
    sys.exit(1)


def opt(name):
    return args[args.index(name) + 1]


def mark(folder):
    folder.mkdir(parents=True, exist_ok=True)
    m = folder / "fake-installed"
    m.write_text(str(int(m.read_text()) + 1) if m.exists() else "1")


if TOOL == "pnpm":
    mark(Path(opt("--dir")) / "node_modules")
elif TOOL == "npm":
    shutil.rmtree(Path(opt("--prefix")) / "node_modules", ignore_errors=True)
    mark(Path(opt("--prefix")) / "node_modules")
elif args[:1] == ["sync"]:
    mark(Path(opt("--project")) / ".venv")
elif args[:1] == ["venv"]:
    venv = Path(args[-1])
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    (venv / "bin" / "python").write_text("#!/bin/sh\n")
    (venv / "pyvenv.cfg").write_text("version = %s\n" % opt("--python"))
elif args[:2] == ["pip", "freeze"]:
    print("requests==2.31.0\npytest==8.0.0\n-e file://%s" % Path(opt("--python")).parents[2])
'''
PKG_TOOLS = ("pnpm", "npm", "uv")
TOOLS = ("vitest", "tsc", "eslint", "pytest", "vite")
_shared: dict = {}  # 脚本内容 -> 这个进程里写好的那一份
_shared_dir: Optional[Path] = None  # 放这些脚本的进程级临时目录，第一次用时建、进程退出时删


def place(path: Path, body: str) -> None:
    """把内容是 body 的可执行脚本放到 path：每个进程只真正写一次（写进进程级的临时目录），之后各用例的 path 是它的硬链接。
    macOS 上新写出来的可执行文件第一次执行要多花 0.07～0.3 秒（实测，同一个文件之后再执行没有这笔开销），每个用例都
    新写一份的话，每个用例都要付一次。硬链接不改路径：脚本按自己所在的目录（fakebin）找状态文件，各用例互不影响。
    用例要换某个假工具的内容时先 unlink 再写（直接写会改到同一个 inode，同进程后面的用例也跟着变）。
    链不上（跨文件系统）时退回复制。"""
    global _shared_dir
    src = _shared.get(body)
    if src is None:
        if _shared_dir is None:
            _shared_dir = Path(tempfile.mkdtemp(prefix="drover-selftest-fakes-"))
            atexit.register(shutil.rmtree, _shared_dir, True)
        src = _shared_dir / f"fake-{len(_shared)}"
        src.write_text(body)
        src.chmod(0o755)
        _shared[body] = src
    try:
        os.link(src, path)
    except OSError:
        shutil.copy2(src, path)


def install(fakebin: Path, python: str) -> None:
    """把假 herdr 和假测试工具放进 fakebin（shebang 用当前解释器）。"""
    fakebin.mkdir(parents=True, exist_ok=True)
    scripts = {"herdr": FAKE_HERDR, **{name: FAKE_TOOL for name in TOOLS}}
    for name, body in scripts.items():
        place(fakebin / name, body.replace("{python}", python, 1))


def install_pkg_tools(fakebin: Path, python: str) -> None:
    """把假 pnpm / npm / uv 放进 fakebin（见 FAKE_PKG）：PATH 里排在本机真的包管理器前面，不联网、不装东西。"""
    for name in PKG_TOOLS:
        place(fakebin / name, FAKE_PKG.replace("{python}", python, 1))


def install_ssh(fakebin: Path, python: str, fail: int, message: str) -> None:
    """把假 ssh 放进 fakebin：前 fail 次打 message、退出 255，之后在本机执行远端命令（见 FAKE_SSH）。"""
    (fakebin / "fake-ssh.json").write_text(json.dumps({"fail": fail, "message": message}))
    place(fakebin / "ssh", FAKE_SSH.replace("{python}", python, 1))
