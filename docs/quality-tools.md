# 验收工具：crapper、dryer

默认编码规范里"控制复杂度""消除重复"两条（改编自 ub-mode，见[设计取舍与致谢](development.md#设计取舍与致谢)）原本靠 Robert C. Martin 的两个工具做约束。install 默认把它们装好，验收时 drover 自动跑，不用 worker 自己装：

| | crapper（[unclebob/crapper](https://github.com/unclebob/crapper)，0BSD） | dryer（[unclebob/dryer](https://github.com/unclebob/dryer)，0BSD） |
|---|---|---|
| 什么时候跑 | 条目验收（`accept`） | 集成检查（`accept --integration`，`flow/integrate.md` 第 3 步） |
| 跑什么 | 只算圈复杂度（不跑测试、不算覆盖率），零点几秒 | 扫全仓找结构相似的函数（相似度 ≥ 0.8），和验证命令一起交给 heavy 调度（大仓库单核约 85 秒） |
| 报什么 | 这次改动碰到的函数里圈复杂度 ≥ 10、而且是新函数或比原来更复杂的（`complexity.over`）；碰到但本来就这么复杂的只作参考（`already_complex`） | 至少一边碰到这次改动行的重复对（`duplicates.pairs`） |
| 要怎么处理 | worker 要么拆，要么在报告里写理由 | 要么合并，要么写理由 |

- **阈值的依据**：crapper 的 CRAP = CC² × (1 − 覆盖率)³ + CC，覆盖率 100% 时 CRAP 就是圈复杂度 CC。所以 CC ≥ 10 的函数测试写得再全，也到不了 ub-mode 要的"CRAP 10 以下"。不跑覆盖率时只能按这个下界查。
- **跑不了不挡验收**：没装、语法包下不来、工具出错时，结果里写"测不了：原因"，不算验收不通过。
- **不往你的仓库里写东西**：两个工具平时会在项目里写 `.metrics/`。drover 让 dryer 把它写进临时目录；crapper 不走它的命令行，直接调它取函数的那一层拿名字、复杂度和行号（它的输出没有行号，没法只挑改动的函数）。所以 worktree 里不会多出 `.metrics/`，仓库自己跟踪的 `.metrics/` 也不会被动到。
- **不分析的文件**：没有扩展名的脚本（比如 `bin/drover`）、测试文件、两个工具不支持的语言，列在 `complexity.skipped_files`。两个工具支持 Clojure、Java、Go、TypeScript / JavaScript、Rust、Python（dryer 不含 JavaScript）。

**怎么装的**：装进 `~/.drover/tools/<工具>`，钉提交（crapper `c757ec7`、dryer `66ff6d2`）：git clone、切到钉的提交、建 `.venv`、`pip install --no-deps -e`（用你自己的 pip 配置），依赖锁了版本：tree-sitter 0.26.1、tree-sitter-language-pack 1.25.2（两个工具自己只写了下限；language-pack 2.x 去掉了它们要用的接口，不锁时新装的机器一分析就报 `ImportError`）。`--no-deps` 只装工具和锁里的这两个，再 `pip check` 核对依赖齐全，不会悄悄装上一个没锁的新版。装完照 drover 验收的调用方式真分析一段样例代码（crapper 取函数和圈复杂度、dryer 找一对故意写的重复），分析不了就算没装上——只跑 `--help` 查不出依赖不兼容。本机已有 Python 3.11+ 时，两个工具各约 18MB，加上装完自检时下好的语法包约 26MB，全新环境实测 `~/.drover/tools` 一共 63MB、34 秒。本机没有 3.11+ 时，drover 还会再下一份自己的 Python（还有 uv）：全新环境实测一共 179MB、71 秒。都是在 macOS arm64 上测的，含 pip、uv、语法包的下载，各人网速不同，实际用时会有出入。

- **已经装坏的会自动重装**：install 的计划阶段（`--check` 也一样）只读 `.venv` 里装着的版本、不联网，和锁的不一样就判为要重装（"依赖版本不对"，写明哪个是什么版本）。`drover update`、重跑 install 时按锁的版本重装。
- **要 Python 3.11+，还要它建得了 venv**：install 先找 PATH 上的 python3.14…python3.11、python3（macOS 自带的是 3.9，不够），再问 uv；每个版本够的再试一下 `import ensurepip, venv`，不行的跳过（Debian / Ubuntu 的 `python3` 没装 `python3-venv` 包时就建不了 venv），计划里写明跳过了哪个。都没有时，用 uv 装一份 3.12 到 `~/.drover/tools/python`（`--no-bin`，不往 `~/.local/bin` 放东西）。连 uv 也没有，就先用 uv 官方安装脚本装一份 drover 私有的到 `~/.drover/tools/bin`（钉版本 0.11.16，它装的 3.12 补丁版本也就跟着定了；`UV_NO_MODIFY_PATH=1`，不改 shell 配置）。都在 drover 自己的目录里，卸载时一起删。
- **系统要求**：锁的这一对在 PyPI 上有 Python 3.11–3.14 的 macOS（arm64、x86_64）和 Linux（x86_64、aarch64）wheel，但 tree-sitter-language-pack 的 wheel 要 macOS 15 及以上、glibc 2.34 及以上的 Linux。更老的系统上 pip 只能拿源码包现编译，要 Rust 工具链，没有就装不上（只记警告）。
- **换版本时**（钉的提交、依赖锁、uv 版本）：先在全新环境（临时 HOME、pip 不用缓存）按改后的 install 真装一遍、真分析一段代码，通过了再改。
- **语法包**：分析某种语言前，要从 GitHub 下载这种语言的 tree-sitter 语法包，放 `~/.drover/tools/grammars`（python、typescript、tsx 三种实测约 29MB、17 秒）。装完那次分析已经下好 Python 的；别的语言第一次分析时再下，下载失败那次报"测不了"，下次验收自动重试。装完那次要是语法包下不来（`DownloadError`，多半是 GitHub 慢、超了语法包库自己的下载时限），那是网络的事、不是装坏了：`.venv` 留着，只记警告，验收第一次分析时再下。
- **装不上**（没网、访问不了 GitHub / PyPI、pip 失败）：删掉半截的 `.venv`，这一项只记警告，drover 其余照装，install 退出码不变；`drover update` 的输出里写"只记警告"。之后重跑 install 或 `drover update` 会按钉的版本补装；`--check` 里只算提示（`!`）。
- **不想要**：`~/.drover/config.json` 写 `"quality_tools": false`（环境变量 `DROVER_QUALITY_TOOLS=0` 也行）。之后不装、不查，验收时两步都不跑；已经装的不会被卸掉，要删就 `rm -rf ~/.drover/tools`。

**手动跑带覆盖率的 crapper 和 mutator**：这两样不默认装、也不默认跑，原因是太重、坑也多（实测）：

- **带覆盖率的 crapper** 会先跑一遍全量测试拿覆盖率（大前端仓库实测 255 秒、约 6 核、4.2GB）。TS 项目还会 `npm install --no-save @vitest/coverage-v8`，改掉 bun / pnpm 装的 `node_modules`。Python 项目在没有 `.venv` 时，会往全局解释器里装 coverage，装不上就把函数全算成 0% 覆盖、误报一片。drover 没有哪一步会产出覆盖率报告：条目验收的 crapper 只算圈复杂度，集成检查（`accept --integration`）不跑 crapper，里面的全量测试也是普通跑、不带覆盖率。所以 `--use-existing-coverage`（mutator 的 `--reuse-coverage` 也一样）只在你自己已经产出了报告时才有用，报告要放在它读的位置：`coverage/` 或 `target/coverage/` 下任意一层的 `lcov.info`（TS、Python 等），Java 的 `target/site/jacoco/jacoco.xml`（多模块的也认一两层子目录里的），Go 的 `coverage.out`（根目录、`target/coverage/` 或 `target/coverage/go/`）。要跑的话经 heavy 排队：

  ```bash
  cd <仓库>
  ~/.drover/bin/drover heavy -- ~/.drover/tools/crapper/crapper --changed                         # 会跑全量测试
  ~/.drover/bin/drover heavy -- ~/.drover/tools/crapper/crapper --use-existing-coverage src/      # 只读你自己产出的覆盖率报告
  ```

  跑完删掉它在仓库里写的 `.metrics/`（TS 项目还有 `target/`）。
- **mutator**（[unclebob/mutator](https://github.com/unclebob/mutator)，0BSD）：下面是在一个 TS（vitest）前端仓库和一个 Java（Maven）仓库上实测过的跑法。先记住三件事：

  1. **相关测试当基线**。`--test-command` 既是基线、也是每个变异要跑的测试，不给就跑全量（TS 是 `npm test`，Java 是 `mvn test`）：又慢，全量有偶发失败时还会报 "Baseline failed"、一个变异都不跑。用 worker 验收时跑的那组测试，或者 `vitest related --run <源文件>`（按静态 import 关系挑测试；实测 148 个测试、一遍 16 秒）。**不要按文件名猜**：实测按名字挑的 4 个测试文件报了 1 处"没抓到"，换成实现方全部测试就抓到了。覆盖率命令（`--coverage-command`）也要换成同一组测试：不换的话覆盖率阶段照样跑全量（vitest 是不带测试文件的 `vitest run --coverage`，Java 是 JaCoCo + `mvn test`）。
  2. **只测改动行**。`--lines` 传这次改动的新行号：`git diff -U0 <base> <head> -- <文件>` 每段 `@@ -… +起,行数 @@` 取"起"到"起 + 行数 − 1"（没写行数是 1 行，行数 0 是纯删除、不取），逗号连起来。实测一个文件从 124 处降到 59 处。
  3. **限 4 个并发**。`--max-workers 4`（默认每核一个）。限了 4 个实测仍占约 5–6.5 核，heavy 把它当整机任务，别的任务的命令要排队（实测一条等了 71 秒）。所以**一个文件一次 `drover heavy`**，不要一条命令喂多个文件，文件之间别的任务能插队；也别同时起两份：heavy 曾把两份没有历史的 mutator 同时放行，组件测试挤到超时，mutator 退出码 2。

  **在临时副本里跑**：它往项目根写 `.metrics/`（结果快照）和 `target/`（worker 目录、覆盖率报告）。编排者用 `drover wt` 建一个探测 worktree、装好依赖再跑，用完先删这两个目录、再 `drover cleanup --probe`；在自己 worktree 里跑的，跑完删掉这两个目录。同一份副本里换了测试集重跑要加 `--mutate-all`，不加会沿用上次"抓到"的结论。

  一个 TS 文件的完整跑法（vitest）：

  ```bash
  cd <临时副本>
  bun add --no-save @vitest/coverage-v8@<和 vitest 同版本>      # 覆盖率插件，实测 1–11 秒，package.json 和锁文件不变
  ~/.drover/bin/drover heavy -- ~/.drover/tools/mutator/mutator \
    --test-command "node_modules/.bin/vitest related --run <源文件>" \
    --coverage-command "node_modules/.bin/vitest related --run --coverage --coverage.reporter=lcov --coverage.reportsDirectory=target/coverage/typescript --coverage.reportOnFailure=true <源文件>" \
    --lines <改动行> --max-workers 4 --mutate-all <源文件>
  ```

  用 worker 验收那组测试时，两处 `related --run <源文件>` 都换成 `run <那组测试文件>`。

  **测试经 `@/` 这类别名引用被改文件时，要一份变异测试专用配置**。worker 目录是符号链接拼的，只有用 `./` 相对路径引用被改文件的模块会跟着复制；配置里用 `__dirname` 算出来的别名指回真实目录，测试读到的是没改过的原文件，报出假的"没抓到"（实测一个文件报了 86 处没抓到，手工核对其中一处是假的）。带 `setupFiles` 的组件测试（jsdom）在 worker 目录里还起不来：报 `Cannot find module '/@fs/…/src/test/setup.ts'`，mutator 报 "Worker build failed before any mutation"、退出码 2。Python 同理：测试用 `Path(__file__).resolve()` 找文件，会解析回原文件。用 `@` 别名指向 src 的 Vite / vitest 项目，在副本根目录放这一份（不提交），两条命令的 `--run` 后面都加 `--config vitest.mutation.config.ts`：

  ```ts
  // vitest.mutation.config.ts
  import { defineConfig, mergeConfig } from "vitest/config";
  import path from "node:path";
  import base from "./vitest.config";

  export default mergeConfig(base, defineConfig({
    resolve: { alias: { "@": path.resolve(process.cwd(), "./src") } },  // "@" 跟着 worker 目录走
    server: { fs: { strict: false } },                                   // 组件测试能读到 worker 目录外的 setup 文件
  }));
  ```

  实测加了以后，手工核对过的那一处报"抓到"，组件测试也能跑。

  **Java（Maven）**：`--test-command "mvn -o -q test -Dtest=<相关测试类，逗号分隔>"`。worker 目录不链接 `target`，每个变异都整仓重编译，实测 17 秒一处（12 处、8 个测试类，235 秒）。本地 Maven 缓存里没有 jacoco-maven-plugin 时离线量不了覆盖率，用 `--no-coverage`（每一处都当测到了来跑）。

  **装**（第一次用）：它要求 crapper 就在旁边的 `../crapper`，所以放 `~/.drover/tools/mutator`（crapper 已经在旁边了）。它自带的入口脚本会拿 PATH 上的 `python3` 建 `.venv`，macOS 上那是 3.9，建不成，所以用 3.11+ 的 python 先手动建好。pip 会装上最新版（实测是 tree-sitter 0.27、tree-sitter-language-pack 2.1.1），crapper 用到时报 `ImportError: cannot import name 'download'`，要钉回 crapper 用的版本：

  ```bash
  git clone https://github.com/unclebob/mutator.git ~/.drover/tools/mutator
  python3.12 -m venv ~/.drover/tools/mutator/.venv          # 任何 3.11+ 的 python；没有就用 ~/.drover/tools/python 里 uv 装的那份
  ~/.drover/tools/mutator/.venv/bin/pip install -e ~/.drover/tools/mutator
  ~/.drover/tools/mutator/.venv/bin/pip install tree-sitter==0.26.1 tree-sitter-language-pack==1.25.2
  ```

  **读结果**：退出码 0 是全抓到，3 是有没抓到的，2 是基线或 worker 目录里没改动的那一遍就失败了（一个变异都没跑），或者旁边找不到 crapper。只看 `--lines` 里那些行的 `KILLED`（抓到）/ `SURVIVED`（没抓到）/ `UNCOVERED`（这组测试根本没跑到）；表末 `Total` 算的是整个文件，还带着同一副本上次的结果。`??`→`||`、`?.`→`.` 这两种没抓到的多半是等价改写，单列；其余没抓到的，在真代码上用同一组测试手工改这一处再跑一遍：测试还是全过，才算真缺口；失败了就是假存活（多半要配上面的专用配置）。

  实测参考：一个文件 372 个相关测试、一遍 0.7 秒，改动行 59 处，113 秒（抓到 45、没抓到 14，其中 11 处是 `??` / `?.`）；另一个文件用 `vitest related`（148 个测试、一遍 16 秒），7 处全抓到，282 秒；Java 一个文件 12 处，235 秒。
- 两个都按原阈值看：CRAP < 10、变异测试的存活者要杀掉。
