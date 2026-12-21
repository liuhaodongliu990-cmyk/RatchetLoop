# RatchetLoop（宪章棘轮范式）

> **Constitutional Ratchet RSI（宪章棘轮递归自进化范式，CR-RSI）** — 一套语言无关、项目通用、由确定性代码强制执行的工程化控制面框架，让多智能体能够安全、可控预算、防 Goodhart 刷分地对任意代码仓开展长程递归自进化。

[English](README.md) · **简体中文** | [范式深度阐述](docs/PARADIGM.md) · [系统架构](docs/ARCHITECTURE.md) · [实战操作手册](docs/PLAYBOOK.md) · [配置参考](docs/CONFIGURATION.md)

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Runtime Deps: PyYAML only](https://img.shields.io/badge/Runtime%20Deps-PyYAML%20only-brightgreen.svg)](pyproject.toml)

---

## 什么是“宪章棘轮范式”（Constitutional Ratchet RSI）？

当前绝大多数自主编码 Agent 循环（`Prompt -> 改代码 -> 跑测试 -> 重复`）都属于**无边界、自导自演、失忆型的单仓循环**。一旦在真实生产项目上连续演进数十轮，它们几乎必然在 6 个结构性维度上失控：删测试/降阈值刷分（Goodhart 崩溃）、头疼医头式打补丁、API 费用失控与重试风暴、污染 Git 历史与误推送、测试集泄露过拟合、以及长会话失忆反复踩坑。

**RatchetLoop** 将经过高复杂度生产系统实战锤炼的演进体系抽象为一套通用工程范式——**宪章棘轮范式（Constitutional Ratchet RSI, CR-RSI）**：

就像机械结构中的**棘轮（Ratchet）与确定性棘爪（Pawl）**一样，系统只允许经过验证且满足复杂度惩罚净收益的演进**单向前进**；即使某条代码路线验证失败触发非破坏性回滚，**制度记忆（ADR / 失败墓园 / 里程碑）与自动化门禁也永不倒退**。一切红线由目标仓库外部的**确定性 Python 控制面引擎**强制兜底，绝不只靠 Prompt 祈祷模型“自觉遵守”。

| 朴素 Agent 自进化循环的典型失效 | **RatchetLoop（宪章棘轮范式）** 的确定性工程解 |
| :--- | :--- |
| **Goodhart 刷分 / 自判崩塌**（Builder 删测试、加 `@skip`、放宽断言、给自己打高分） | **三权分立**：AST/Diff 测试防篡改守卫 + Layer-0 不可变符号锁 + 跨模型对抗红队（Critic）+ 密封盲投委员会（严禁作者自投、架构师强制回避、安全一票否决权 `VETO_SAFETY`）。 |
| **盲目冒进与补丁堆砌**（不查根因直接改代码，同类 Bug 反复返工） | **反冒进六阶段闭环（CR-RSI v2）**：强制 0 行代码的 Phase B 深度复盘（第一性原理 $\ge 3$ 层 5-Whys、不变量、反事实计划、$\ge 2$ 跨学科视角）、Phase C 蓝图锁、每阶段独立架构师 `APPROVED` 审查与 Phase F 交付对账门禁。 |
| **预算失控、账本漂移与密钥泄露**（子进程直连密钥、加额后 `exhausted` 粘滞死锁、绕过网关） | **SSOT 预算生命周期 + `ratchet gateway exec`**：密码学 `MS-XXXX` 互锁 + 一行式零密钥托管命令执行；独立终身额度池（严禁跨池挪用）；`topup` 原子解锁、`record-direct-spend` 幂等补记与 `reconcile-external` 外部非 RSI 消费归因隔离。 |
| **静默降级与跨模式耦合**（单测全绿但线上静默 Fallback 或云端/本地路径耦合） | **Fail-Closed 运行时遥测门禁 + 模型锁盲投 + 隔离守卫**：`telemetry_gate.py` 拦截高 Fallback 率、零 WARN 静默降级与空证据结论；`admission_vote.py` 强制全链路满血思考（禁用 `-low`/`-medium`/`flash-lite`）；`funnel.py` 支持声明式 `isolation_boundaries`。 |
| **昂贵且不可复现的外部评估** | **0 成本 Fail-Closed VCR 录像回放**：网关自动脱敏录制 Cassette（大体积 base64 媒体折叠为 SHA-256 摘要）；`VCRReplayServer` 通过 4 级确定性签名离线回放，未命中一律 Fail-Closed 返回 `404`，绝不伪造响应。 |
| **目标仓污染与最后一公里交付漂移**（`git add .`、擅自 `git push`、发布包内外网端口混配） | **双仓确定性 Governor + Phase F 只读交付对账**：Governor 代码层物理禁止 `git push`、仅向 `ratchet/main` 压扁合并、非破坏性回滚永不回退 `memory/`；`delivery_audit.py` 只读校验分支晋升一致、LAN(`0.0.0.0`) 与仅本机(`127.0.0.1`) 端口边界，以及 `<5ms` 零解压 ZIP `release.json` SHA-256 核验。 |
| **评估集泄露与过拟合** | **双盲校准评审 + 认知策略蒸馏 + 反污染防火墙**：Fail-Closed 盲测脱敏 + 8 门统计校准（$\kappa$/Bootstrap CI/Gwet's AC1）；`cognitive_distill.py` 校验双考官仲裁证据锚点与无硬编码通用机制映射。 |
| **长程上下文失忆与索引过期**（几十轮后忘掉架构决策，或新增 ADR 未重索引） | **四层制度记忆 + 自愈 `<4 KB` FTS5 召回**：Git 轻量纯文本随仓演进，`memory_recall.py` 通过 SHA-256 源文件指纹自动检测过期并在召回时亚秒级自愈重建，同时结合 Git Diff 自动标记 `[STALE-CHECK-REQUIRED]`。 |

---

## 核心架构一览

### 1. 双仓控制面拓扑（Twin-Repo Control Plane）

```text
+===========================================================================+
|                 控制面仓库  (my-project-ratchet/)                          |
|                                                                           |
|  constitution/  [不可变宪章层]           memory/  [单调只增制度记忆层]       |
|   ├── north_star.yaml (北极星与MDL)      ├── decisions_adr.jsonl     (L1) |
|   ├── boundaries.yaml (沙箱与红线锁)     ├── entity_cards/*.md       (L1) |
|   ├── guiding_principles.yaml (5-Whys)   ├── graveyard.jsonl         (L2) |
|   ├── validation_voting.yaml (盲投票席)  ├── milestones/MS-XXXX.md   (L2) |
|   ├── rate_card.yaml & funnel.yaml       ├── plans/wave_XX_plan.md   (L2) |
|   ├── loop_paradigm.md                   ├── retrospectives/*.md     (L2) |
|   └── val_profiles.local.yaml (本地密钥) ├── handoffs/*.md           (L3) |
|                                          ├── val_budget_ledger.json       |
|  evolving/  [有界 1-in-1-out 经验层]     └── memory_index.sqlite  (FTS5)  |
|   ├── guidelines.md      (<= 200 行)                                      |
|   └── critic_checklist.md (<= 100 行)                                     |
|                                                                           |
|  确定性 Python 治理引擎 (`ratchet` CLI)                                    |
|   Governor │ Sandbox │ Hygiene │ Funnel │ Vote │ Interlock │ Gateway │ VCR |
+=====================================+=====================================+
                                      |
          双仓锁步 Git Tag             |  短路径隔离 Git Worktree
      (ratchet-cp/ms-XXXX-pass)       |  (洗白环境变量、0 真实密钥、
                  <------------------>|   安全卸载 Junction/Symlink 共享依赖)
                                      v
+===========================================================================+
|                   目标业务仓库  (my-project/)                              |
|                                                                           |
|   main / master  ───────────► 100% 保持原样（仅由人类审核后发布晋升）        |
|   ratchet/main   ───────────► 经全套门禁验证后的单向棘轮压扁合入主干         |
|   ratchet/abandoned-* ──────► 完整保留失败分支证据（严禁 reset --hard）     |
+===========================================================================+
```

### 2. 反冒进六阶段棘轮闭环（6-Phase RatchetLoop，CR-RSI v0.2.0）

1. **Phase A — 实证采集（Empirical Capture）**：收集上一版本 `v(N-1)` 的客观指标、VCR Cassette、基准耗时与结构健康度。
2. **Phase B — 0 行代码深度缺陷复盘（Unhurried Shortcomings Post-Mortem）**：自愈式召回 `<4 KB` `MemoryBrief` 避开墓园死胡同；用**第一性原理 5-Whys（深度 $\ge 3$）**定位被破坏的不变量，结合 **$\ge 2$ 个跨学科理论透镜**，并可选通过双考官高分歧仲裁蒸馏无硬编码通用机制（`ratchet distill verify`）。
3. **Phase C — 锁定迭代蓝图门禁（Blueprint Gate）**：在任何 Builder 写代码之前锁定 `memory/plans/wave_XX_plan.md`（含反事实测试计划与 **0% 重叠并行文件所有权矩阵**），经 `ratchet loop check-plan` 校验通过才放行。
4. **Phase D — 隔离执行 + 对抗红队 + 每阶段独立架构师审查**：在短路径隔离 Worktree 中并行开发；经跨模型对抗红队与独立架构师满血阶段审查（`verdict == APPROVED`）；跑通 `V0`（符号锁、测试防篡改 AST、文件行数上限、LF 字节校验、跨模式隔离守卫 `isolation_boundaries`）+ `V1` 离线漏斗。
5. **Phase E — 计量验收、运行时遥测门禁、MDL 棘轮与三层制度化**：
   - 模型锁密封盲投（`ratchet vote`，禁降级思考）→ `MS-XXXX` 互锁 → 通过 `ratchet gateway exec` 零密钥执行 `V2` 验证并自动录制脱敏 Cassette；
   - 通过 Fail-Closed `ratchet telemetry check` 封堵高 Fallback 率、静默降级与空证据结论；
   - 按 **MDL 复杂度惩罚净效用** $\Delta U_{\text{net}} = \sum w_i \Delta m_i - \lambda \cdot \mathrm{MDL}(\Delta c) \ge \Delta U_{\min}$ 判定棘轮合入，调用 `ratchet milestone record-wave` 归档，并将共性根因沿 **Tier 3 规范 → Tier 2 Skill → Tier 1 确定性门禁** 逐级沉淀。
6. **Phase F — 最后一公里交付与生产一致性门禁（只读 `ratchet delivery audit`）**：
   - 只读核验 `ratchet/main` 与 `main` 晋升一致与工作树洁净度；
   - 核验内网服务（`0.0.0.0`）与底层敏感服务（锁定 `127.0.0.1`）的暴露边界；
   - `<5ms` 零解压读取发布包 ZIP 中央目录 `release.json`，校验提交 SHA、策略字段与全量二进制 SHA-256 完整性。

---

## 实战验证背书

RatchetLoop 并非纸上谈兵的概念包装，而是从一个真实高复杂度生产级多模态 AI 评估系统（Go + Python + TypeScript + 多模态大模型 + 50 Hz 物理传感器）的持续演进与元自省重构中直接提炼而成（**CR-RSI v0.2.0**）：

- 连续稳定运行 **40 个演进 Wave**、**18 个正式验证里程碑（`MS-0001`–`MS-0018`）**，横跨 **10+ 个独立评估领域**；
- 产出 **176 次受控棘轮提交**并干净晋升至 `main`，自主演进全程 **`0` 次未经授权推送**；
- 跨模型对抗红队与每阶段独立架构师审查以 **0 外部费用**累计预合入拦截 **72+ 个真实缺陷**；
- 消除静默降级并启用 Fail-Closed 运行时遥测门禁后，线上结构化契约落盘率达 **95.24%**；
- 多供应商独立终身预算池精确核算至小数点后 6 位，支持授权追加审计、外部消费对账与零跨池挪用。

现在，这套完整范式已被彻底去领域化、配置化与跨平台化（Windows / Linux / macOS），可直接用于任意语言与任意规模的软件工程项目。

---

## 60 秒快速上手

### 1. 安装（仅依赖 `PyYAML` + Python 3.10+）

```bash
git clone https://github.com/liuhaodongliu990-cmyk/RatchetLoop.git
cd RatchetLoop
python -m pip install -e ".[dev]"
ratchet --version
```

### 2. 零密钥跑通完整五阶段端到端演示

无需配置任何外部大模型 API Key，一键体验双仓初始化 → 蓝图门禁 → Worktree 隔离 → V0 漏斗 → 5 席盲投 → `MS-0001` 互锁 → 本地计量网关（含内置 Mock 上游）→ 0 成本 VCR 离线回放 → MDL 棘轮合入 → `<4 KB` FTS5 记忆召回：

```bash
python examples/demo_quickstart.py
```

### 3. 一键接入你自己的任意项目

```bash
# 为目标仓库在相邻目录生成独立的双仓控制面
ratchet init \
  --target /path/to/your-project \
  --dir /path/to/your-project-ratchet \
  --currency RMB

# 创建 T0 双仓黄金基线 Tag 与本地 `ratchet/main` 演进分支
ratchet --control-plane /path/to/your-project-ratchet governor checkpoint-t0

# 检查控制面状态、磁盘红线、evolving 行数上限与预算余额
ratchet --control-plane /path/to/your-project-ratchet status

# 可选：向工作区安装随包 Agent Skill（支持 Antigravity / Claude Code / Codex / Cursor / Gemini CLI）
ratchet install-skill --workspace /path/to/your-project
```

---

## 核心 CLI 命令速查

所有命令默认输出结构化 UTF-8 JSON（`memory recall` 输出可直接注入上下文的 Markdown），违规时返回非零退出码，天然适配 CI 与多智能体编排器：

| 命令 | 职责 |
| :--- | :--- |
| `ratchet init --target <仓> --dir <控制面>` | 为任意目标项目一键生成完整双仓控制面与 12 份宪章/经验模板 |
| `ratchet install-skill [--workspace <目录>]` | 安装 `SKILL.md` 至 `.agents/skills/ratchetloop/SKILL.md` |
| `ratchet status` | 检查控制面路径、磁盘安全水位、`evolving/` 行数红线与预算状态 |
| `ratchet memory rebuild` / `freshness` / `recall --query ...` | 亚秒级重建/校验 FTS5 源文件指纹新鲜度，自动自愈召回 `<4 KB` 防过期 `MemoryBrief` |
| `ratchet loop check-plan --plan <md>` | 审计 Phase B/C 迭代蓝图（5-Whys $\ge 3$、不变量、反事实计划、$\ge 2$ 跨学科视角） |
| `ratchet loop check-evolving` | 校验 `guidelines.md <= 200L` 与 `critic_checklist.md <= 100L` 硬上限 |
| `ratchet loop mdl-score --input-json <file>` | 计算 MDL 惩罚净效用 $\Delta U_{\text{net}}$ 并输出棘轮接收/拒绝裁决 |
| `ratchet sandbox create` / `remove` / `check-cmd` | 管理短路径隔离 Worktree（先安全卸链再删除）与 Builder 命令防火墙 |
| `ratchet funnel --repo <路径> --tier all --base-ref HEAD` | 执行配置驱动的 `V0`（符号锁/测试防篡改/LOC/LF/跨模式隔离）+ `V1` 离线漏斗 |
| `ratchet hygiene check-staged` / `safe-gc` | 提交前防膨胀/防二进制/防密钥/防 CRLF 防火墙与安全 GC |
| `ratchet governor checkpoint-t0` / `commit-local` / `snapshot-pre-risky` / `rollback-reopt` | 严禁 `git push` 的双仓本地检查点、合规提交与保留记忆的非破坏性回滚 |
| `ratchet vote --tier major --author <作者> --ballots-json <文件>` | 模型锁密封盲投计票（防自投、禁降级思考、强制回避/替补、一票安全否决） |
| `ratchet milestone verify` / `record-wave` / `sync-md` | 校验互锁令牌、归档架构师批准的 Wave 里程碑、或幂等同步独立 `MS-*.md` 档案 |
| `ratchet gateway status` / `topup` / `record-direct-spend` / `reconcile-external` / `exec` | SSOT 预算生命周期管理、授权提额解锁、外部消费对账与一行式零密钥托管执行 |
| `ratchet telemetry check --eval-dir <目录>` | Fail-Closed 运行时遥测门禁（封堵高 Fallback 率、零 WARN 静默降级、空证据结论） |
| `ratchet distill verify --dossier <json>` | 校验双考官分歧仲裁、无硬编码认知策略映射与每阶段架构师 `APPROVED` 凭证 |
| `ratchet delivery audit --repo <路径> --spec <yaml>` | Phase F 只读交付对账（分支晋升一致、LAN/本机端口边界、`<5ms` ZIP `release.json` SHA-256） |
| `ratchet vcr inspect --cassette <jsonl>` | 检查脱敏 VCR Cassette 录像质量与策略合规性 |
| `ratchet sentinel --reap-stale --rotate-runs --prune-eval-caches` | 磁盘水位监测、Worktree 清理、缓存配额修剪与评估媒体缓存瘦身（100% 保留 JSON/MD 审计文件） |
| `ratchet decontaminate --fixture <json>` | 扫描开发测试样本是否存在 Holdout ID、SHA-256、PII 或区间指纹泄露 |

---

## 运行全量测试

```bash
python -m pytest -v
```

## 开源协议

本项目基于 [Apache License 2.0](LICENSE) 协议开源。
