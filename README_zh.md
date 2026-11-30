<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="pics/logo.png">
    <img alt="specular" src="pics/logo.png" width=40%>
  </picture>
</p>

<h2 align="center">
面向自动化漏洞发现的规模化形式化规约框架
</h2>

<p align="center">
  <a href="https://arxiv.org/abs/2607.25333">
    <img src="https://img.shields.io/badge/arXiv-2607.25333-b31b1b.svg" alt="arXiv: 2607.25333">
  </a>
  <a href="https://github.com/weiliu1031/Specular/actions/workflows/ci.yml">
    <img src="https://github.com/weiliu1031/Specular/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI">
  </a>
  <a href="https://github.com/weiliu1031/Specular/blob/main/LICENSE">
    <img src="https://img.shields.io/badge/license-Apache--2.0-blue.svg" alt="License: Apache 2.0">
  </a>
</p>

<p align="center">
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

> **关于本分支（无 JVM 版说明）**：本仓库基于 [specular-org/Specular](https://github.com/specular-org/Specular) 修改，初衷很直接——我们不希望在本地安装和维护 Java、JVM 或 Maven 环境。因此我们将底层的 TLC、SANY 和 Java 版 CFA 整体替换为原生 Rust 工具链（[`tlx`](https://github.com/tlaplus-x/tlx) 与内置的 `specular-sema`），完整保留了 `specular run`、`specular-lite`、轨迹验证、VAV 分析、反例重放和断点调试等原有工作流与用法。受限于 `tlx` 与原版 TLC 的差异，少数边缘能力暂不支持：`-C`（出错后继续收集所有违例）、`-f`（模拟模式轨迹落盘）、自定义 Java Module Override、TLC 二进制 `.bin` 轨迹、嵌套子表达式级覆盖率，以及交互式单步调试（`step_over`/`step_into`/`step_out`）。

> **网络安全策略说明**：部分模型提供商可能会将漏洞复现判定为网络安全风险并拦截。建议通过[混合 Agent 配置](docs/Usage.md#hybrid-agent-configuration)将漏洞复现阶段（`confirm`）分配给不会拦截该流程的模型（如 GLM-5.4）。若希望使用最新的 OpenAI 或 Anthropic 模型执行复现，可申请对应的 Trusted Access（[OpenAI](https://chatgpt.com/cyber)、[Anthropic](https://portal.anthropic.com/programs/cvp)），或通过 [`--policy-retries`](docs/Usage.md#agents-and-authentication) 让 Specular 自动重试被拦截的 Agent。

> **Specula 现已更名为 Specular**：如需从旧版本升级，请参考 [Switching from Specula](docs/Usage.md#switching-from-specula)。

Specular（原名 Specula）用于发现并发与分布式系统代码中的深层缺陷。它借助编码 Agent 为目标系统编写 TLA+ 规约（包括刻画系统正确性属性的不变量，以及描述系统实现的形式化模型），随后对规约进行模型检查，并将发现的反例在代码级复现验证。Specular 已在众多开源项目中发现了深层 Bug。

我们维护了一份 [Specular 发现的 Bug 列表](https://docs.google.com/spreadsheets/d/1AVXdKjNfD4952hZqyB-_wTdrzeTw0SD73f3F0zWJ0as)。欢迎与我们交流你的使用体验和发现的问题！

你可以在 [案例归档仓库](https://github.com/specular-org/specula-case-studies) 中浏览完整报告、模型与复现证据。仓库内的 `case-studies` 子模块固定了当前检出版本对应的归档与[系统和运行索引](https://github.com/specular-org/specula-case-studies/blob/2797de3e0801442d3451f26491ccfe876aaf2f2f/catalog/README.md)。

## 环境依赖

- Python 3.10+ 及 pip
- [uv](https://docs.astral.sh/uv/)
- **无需 JVM**：Specular 使用原生 Rust TLA+ 后端（`tlx` 与 `specular-sema`）。运行 `specular setup` 或 `specular-lite` 时会自动下载并校验适用于 macOS/Linux（x64/arm64）的预编译二进制包；仅在需要从源码回退编译时才用到 `cargo`（Rust）。
- GitHub CLI `gh`
- 受支持的编码 Agent（Claude Code、Codex、Copilot CLI、OpenCode、Pi 或 Antigravity CLI `agy`）。欢迎在 [adapters](./scripts/launch/adapters) 目录贡献新的 Agent 适配器。
- 编码 Agent（Specular 依赖编码 Agent 阅读源码、推断不变量并分析反例）。
- **机器配置**：建议至少 32 GB 内存和 100 GB 可用磁盘空间，内存越大越好。详见[使用指南](./docs/Usage.md)。

> **Windows 用户**：请在 [WSL2](https://learn.microsoft.com/windows/wsl/install) 中运行 Specular，目前暂不支持原生 Windows（WSL2 之外）。

## 推荐的编码 Agent

我们推荐使用以下经过持续测试的编码 Agent：
* Claude Code（搭配 Claude Opus 5.5 或 Fable 5.2）
* Codex（搭配 GPT-6-Astra 或 GPT-6.1-Sol）

其他较强的编码 Agent 也可以工作，但我们在日常开发中未对其进行常规回归测试。近期我们也在 Claude Code 上测试了最新的 GLM、Kimi 与 DeepSeek 模型（详见[使用指南](./docs/Usage.md)）。

**对于最新的 OpenAI 与 Anthropic 模型**，请分别通过 [OpenAI](https://chatgpt.com/cyber) 和 [Anthropic](https://portal.anthropic.com/programs/cvp) 申请 Trusted Access。若未开通权限，提供商可能会在确认阶段拦截漏洞复现请求；若暂时无法获取权限，可通过[混合配置](./docs/Usage.md#hybrid-agent-configuration)为该阶段指定其他 Agent 或模型。

## 安装与配置

```bash
git clone https://github.com/weiliu1031/Specular.git && cd Specular
uv tool install -e .   # 安装 `specular` 命令
specular setup          # 自动安装原生 tlx/specular-sema、Agent Skills 与 MCP 工具
```

<details>
<summary>手动配置</summary>

你需要将 Specular 的 Agent Skills 和 MCP 工具配置到你的编码 Agent 中：

- 将 [Specular 的 `skills` 目录](https://github.com/weiliu1031/Specular/tree/main/skills)软链接到编码 Agent 读取的技能目录，例如 Claude Code 的 `~/.claude/skills` 或 `.claude/skills`，Codex 的 `~/.codex/skills` 或 `.agents/skills`，以及 Copilot CLI 的 `.github/skills`。
- 将 `trace_debugger`、`spec_analyzer` 和 `inv_checking_tool` 三个 [MCP 工具](https://github.com/weiliu1031/Specular/tree/main/tools/)添加到 Agent 配置中。这三个工具均原生无 JVM 运行，无需 Java 或 Maven（`spec_analyzer` 使用 `specular-sema --vav`，并自带纯 Python 回退实现）。

```bash
# for trace debugger MCP
cd tools/trace_debugger
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cd ../..  # return to the Specular repository root

# for Claude Code
claude mcp add --transport stdio --scope project \
    tracedebugger \
    --env "SPECULAR_ROOT=$PWD" -- \
    "$PWD/tools/trace_debugger/.venv/bin/python" \
    "$PWD/tools/trace_debugger/mcp_server.py"

# for Codex
codex mcp add tracedebugger \
	--env "SPECULAR_ROOT=$PWD" -- \
	"$PWD/tools/trace_debugger/.venv/bin/python" \
	"$PWD/tools/trace_debugger/mcp_server.py"

# for GitHub Copilot CLI 1.0.21+
copilot mcp add tracedebugger \
    --env "SPECULAR_ROOT=$PWD" -- \
    "$PWD/tools/trace_debugger/.venv/bin/python" \
    "$PWD/tools/trace_debugger/mcp_server.py"
```

较旧版本的 Copilot CLI 会跳过自动 MCP 配置，请升级至最新版本以启用该功能。

</details>

## 自动模式

```bash
specular run mysys \
  --artifact=/path/to/repo \
  --guidance=/absolute/path/to/mysys-guidance.md
```

`mysys-guidance.md` 为可选项，但强烈推荐使用。它用于引导 Specular 聚焦于目标模块与核心场景，并在多次运行之间保持一致的建模范围。我们提供了[模板](./docs/modeling-guidance-template.md)和[示例](./docs/modeling-guidance-example.md)。

运行产物保存在 `runs/<run-id>` 目录下。运行结束后，建议先查看 `runs/latest/pipeline-summary.md`。

传入 `--keep-original` 可以保持原始源码目录不被修改：Specular 会在私有副本上运行相同的 Agent，并将可审阅的源码补丁输出到 `runs/<run-id>/mysys/changes.patch`。被忽略的构建产物不会内联进补丁，二进制和轨迹文件也会保留在私有副本中，Specular 不会自动修改原始工作区。

更多详细用法与参数说明请参见[使用指南](./docs/Usage.md)。

## 持续验证（Continuous Verification）

初始化持久化的模型与插桩测试框架，随后对后续源码变更执行增量验证：

```bash
specular run --ci-init --ci-dir=/work/mysys-ci \
  --artifact=/path/to/repo --guidance=/path/to/mysys-guidance.md mysys
specular run --incremental --ci-dir=/work/mysys-ci
```

请将 CI 目录放在源码仓库外部。配置方式、结果解读与 GitHub Actions 工作流见 [Add Specular to CI](docs/Usage.md#add-specular-to-ci)。如果已有现成的 TLA+ 模型和验证资产，可通过 [Bring Your Own Model](docs/Usage.md#bring-your-own-model-byom) 导入。

## 交互模式

在 Specular 目录中打开你的编码 Agent。整个工作流由一系列 Skill 组成，前一步的输出作为下一步的输入：

`code-analysis` → `spec-generation` → `harness-generation` → `validation-workflow` → `bug-confirmation`

（在 `specular setup` 中选择 `y` 后，Codex 可直接使用 `$code-analysis`、`$spec-generation` 等；在插件模式下使用 `$specular-codex:code-analysis`、`$specular-codex:spec-generation` 等。）

开始时，向 Agent 说明目标项目并调用第一个 Skill：

```
This project is a Go implementation of Tendermint BFT consensus (cometbft/cometbft).
The reference algorithm is the Tendermint paper (arXiv:1807.04938). Run /code-analysis.
```

每个 Skill 都会在 `.specular-output` 中生成输出文件（例如 `modeling-brief.md`、`base.tla`、轨迹文件等），供下一个 Skill 消费。前一个 Skill 完成后再调用下一个即可；也可以单独运行任意 Skill（例如直接对已有规约运行 `validation-workflow`）。

## 更新日志

版本发布历史与重要变更见 [CHANGELOG.md](CHANGELOG.md)。

## 谁在使用 Specular？

来自以下机构的研究人员和工程师正在使用 Specular：

<p align="center">
  <a href="https://www.google.com"><img src="docs/logos/google.png" height="37" alt="Google"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.microsoft.com"><img src="docs/logos/microsoft.png" height="26" alt="Microsoft"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.amazon.com#gh-light-mode-only"><img src="docs/logos/amazon.png" height="35" alt="Amazon"></a><a href="https://www.amazon.com#gh-dark-mode-only"><img src="docs/logos/amazon-dark.png" height="35" alt="Amazon"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.nvidia.com#gh-light-mode-only"><img src="docs/logos/nvidia.png" height="25" alt="NVIDIA"></a><a href="https://www.nvidia.com#gh-dark-mode-only"><img src="docs/logos/nvidia-dark.png" height="25" alt="NVIDIA"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.oracle.com"><img src="docs/logos/oracle.png" height="16" alt="Oracle"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.huawei.com#gh-light-mode-only"><img src="docs/logos/huawei.png" height="48" alt="Huawei"></a><a href="https://www.huawei.com#gh-dark-mode-only"><img src="docs/logos/huawei-dark.png" height="48" alt="Huawei"></a>
</p>

<p align="center">
  <a href="https://www.alibabagroup.com#gh-light-mode-only"><img src="docs/logos/alibaba.png" height="18" alt="Alibaba Group"></a><a href="https://www.alibabagroup.com#gh-dark-mode-only"><img src="docs/logos/alibaba-dark.png" height="18" alt="Alibaba Group"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.uber.com#gh-light-mode-only"><img src="docs/logos/uber.png" height="22" alt="Uber"></a><a href="https://www.uber.com#gh-dark-mode-only"><img src="docs/logos/uber-dark.png" height="22" alt="Uber"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.antgroup.com#gh-light-mode-only"><img src="docs/logos/ant-group.png" height="39" alt="Ant Group"></a><a href="https://www.antgroup.com#gh-dark-mode-only"><img src="docs/logos/ant-group-dark.png" height="39" alt="Ant Group"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.mongodb.com#gh-light-mode-only"><img src="docs/logos/mongodb.png" height="30" alt="MongoDB"></a><a href="https://www.mongodb.com#gh-dark-mode-only"><img src="docs/logos/mongodb-dark.png" height="30" alt="MongoDB"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.datadoghq.com#gh-light-mode-only"><img src="docs/logos/datadog.png" height="29" alt="Datadog"></a><a href="https://www.datadoghq.com#gh-dark-mode-only"><img src="docs/logos/datadog-dark.png" height="29" alt="Datadog"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.cloudera.com"><img src="docs/logos/cloudera.png" height="16" alt="Cloudera"></a>
</p>

<p align="center">
  <a href="https://shopee.com"><img src="docs/logos/shopee.png" height="35" alt="Shopee"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://milvus.io"><img src="docs/logos/milvus.png" height="27" alt="Milvus"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://ozone.apache.org#gh-light-mode-only"><img src="docs/logos/ozone.png" height="25" alt="Apache Ozone"></a><a href="https://ozone.apache.org#gh-dark-mode-only"><img src="docs/logos/ozone-dark.png" height="25" alt="Apache Ozone"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://ratis.apache.org#gh-light-mode-only"><img src="docs/logos/ratis.png" height="27" alt="Apache Ratis"></a><a href="https://ratis.apache.org#gh-dark-mode-only"><img src="docs/logos/ratis-dark.png" height="27" alt="Apache Ratis"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://asterinas.github.io"><img src="docs/logos/asterinas.png" height="31" alt="Asterinas"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://sregym.com"><img src="docs/logos/sregym.png" height="31" alt="SREGym"></a>
</p>

<p align="center">
  <a href="https://foundation.tlapl.us#gh-light-mode-only"><img src="docs/logos/tlaplus.png" height="28" alt="TLA+ Foundation"></a><a href="https://foundation.tlapl.us#gh-dark-mode-only"><img src="docs/logos/tlaplus-dark.png" height="28" alt="TLA+ Foundation"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://illinois.edu#gh-light-mode-only"><img src="docs/logos/uiuc.png" height="32" alt="University of Illinois Urbana-Champaign"></a><a href="https://illinois.edu#gh-dark-mode-only"><img src="docs/logos/uiuc-dark.png" height="32" alt="University of Illinois Urbana-Champaign"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.berkeley.edu#gh-light-mode-only"><img src="docs/logos/berkeley.png" height="35" alt="UC Berkeley"></a><a href="https://www.berkeley.edu#gh-dark-mode-only"><img src="docs/logos/berkeley-dark.png" height="35" alt="UC Berkeley"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.purdue.edu#gh-light-mode-only"><img src="docs/logos/purdue.png" height="36" alt="Purdue University"></a><a href="https://www.purdue.edu#gh-dark-mode-only"><img src="docs/logos/purdue-dark.png" height="36" alt="Purdue University"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.nyu.edu#gh-light-mode-only"><img src="docs/logos/nyu.png" height="38" alt="New York University"></a><a href="https://www.nyu.edu#gh-dark-mode-only"><img src="docs/logos/nyu-dark.png" height="38" alt="New York University"></a>
</p>

<p align="center">
  <a href="https://www.virginia.edu#gh-light-mode-only"><img src="docs/logos/uva.png" height="36" alt="University of Virginia"></a><a href="https://www.virginia.edu#gh-dark-mode-only"><img src="docs/logos/uva-dark.png" height="36" alt="University of Virginia"></a>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://ucsd.edu#gh-light-mode-only"><img src="docs/logos/ucsd.png" height="24" alt="UC San Diego"></a><a href="https://ucsd.edu#gh-dark-mode-only"><img src="docs/logos/ucsd-dark.png" height="24" alt="UC San Diego"></a>
</p>

## 致谢

衷心感谢以下机构与个人的大力支持：
* TLA+ Foundation
* OpenAI
* Anthropic（AI for Science Program）
* Qingrong Chen

## 开源协议

[Apache License 2.0](LICENSE)。
