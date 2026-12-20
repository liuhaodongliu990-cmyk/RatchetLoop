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
| **盲目冒进与补丁堆砌**（不查根因直接改代码，同类 Bug 反复返工） | **反冒进五阶段闭环**：每轮更新前强制执行 **0 行代码**的 Phase B 深度复盘（第一性原理 $\ge 3$ 层 5-Whys、明确被破坏的不变量、反事实测试计划、$\ge 2$ 个跨学科视角），锁定 Phase C 蓝图并通过 `ratchet loop check-plan` 后方可写代码。 |
| **预算失控与密钥泄露**（把真实云端 API Key 直接塞给子 Agent，无限重试烧钱） | **密码学里程碑互锁 + 本地回环计量网关**：真实 Key 永不进入子进程（仅下发绑定 `127.0.0.1` 的一次性 Nonce）、多供应商终身预算池严格独立（严禁跨池挪用）、请求前保守预占、达上限返回零重试安全 `HTTP 400`。 |
| **昂贵且不可复现的外部评估** | **0 成本 Fail-Closed VCR 录像回放**：网关自动脱敏录制 Cassette（大体积 base64 媒体折叠为 SHA-256 摘要）；`VCRReplayServer` 通过 4 级确定性签名离线回放，未命中一律 Fail-Closed 返回 `404`，绝不伪造响应。 |
| **目标仓污染与破坏性回滚**（`git add .` 提交二进制/密钥、`reset --hard` 抹掉教训、擅自 `git push`） | **双仓控制面 + 确定性 Governor**：控制面与目标仓物理分离；Governor 代码层物理禁止 `git push`、只允许显式白名单暂存、拦截二进制/NUL/密钥/CRLF、仅向本地 `ratchet/main` 压扁合并（`main` 100% 零污染）；回滚时归档 `abandoned-*` 并仅还原控制面的 `evolving/`，**绝不回退 `memory/`**。 |
| **评估集泄露与过拟合** | **双盲校准评审 + 零泄露反污染防火墙**：脱敏器 Fail-Closed 剥离系统预测/分数/PII 生成盲测包；8 门校准认证（Cohen's $\kappa$ + Bootstrap 95% CI + Gwet's AC1）达标后才准许产出真值；反污染防火墙拦截任何 Holdout ID、SHA-256 与 $L_\infty$ 区间指纹泄露进开发测试。 |
| **长程上下文失忆**（几十轮之后忘掉架构决策和历史死胡同） | **四层制度记忆 + `<4 KB` FTS5 飞行前召回**：轻量纯文本随 Git 演进（ADR、实体卡、失败墓园、里程碑、蓝图、复盘、交接单），亚秒级重建 SQLite WAL+FTS5 索引，每轮自动输出 `<4 KB` `MemoryBrief`，并结合 Git Diff 自动标记 `[STALE-CHECK-REQUIRED]`。 |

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

### 2. 反冒进五阶段棘轮闭环（5-Phase RatchetLoop）

1. **Phase A — 实证采集（Empirical Capture）**：收集上一版本 `v(N-1)` 的客观指标、VCR Cassette、基准耗时与结构健康度。
2. **Phase B — 0 行代码深度缺陷复盘（Unhurried Shortcomings Post-Mortem）**：飞行前召回 `<4 KB` `MemoryBrief` 避开墓园死胡同；用**第一性原理 5-Whys（深度 $\ge 3$）**定位被破坏的不变量，并强制结合 **$\ge 2$ 个跨学科理论透镜**（控制论、编译/硬件架构、形式化方法、安全工程、信息论、机制设计、信号处理、分布式系统、排队论）做结构性综合。
3. **Phase C — 锁定迭代蓝图门禁（Blueprint Gate）**：在任何 Builder 写代码之前锁定 `memory/plans/wave_XX_plan.md`（含反事实测试计划与 **0% 重叠并行文件所有权矩阵**），经 `ratchet loop check-plan` 校验通过才放行。
4. **Phase D — 隔离执行 + 跨模型对抗红队（Isolated Execution + Cross-Model Critic）**：在短路径隔离 Worktree 中并行开发；强制由不同模型/角色的红队依据 `evolving/critic_checklist.md` 做 0 成本预合入审查；跑通 `V0`（静态符号锁、测试防篡改 AST、文件行数上限、LF 字节校验）+ `V1`（竞态/离线 VCR 确定性回放）全套 0 费用漏斗。
5. **Phase E — 计量验收、MDL 棘轮与三层制度化（Metered Validation & Institutionalization）**：
   - 通过密封盲投委员会投票（`ratchet vote`）→ 写入 `MS-XXXX` 档案并签发 SHA-256 互锁令牌 → 经本地计量网关运行 `V2` 验证并自动录制脱敏 Cassette；
   - 按 **MDL 复杂度惩罚净效用** 判定是否棘轮合入：
     $$\Delta U_{\text{net}} = \sum_{i} w_i \, \Delta m_i \;-\; \lambda \cdot \mathrm{MDL}(\Delta c) \;\ge\; \Delta U_{\min}$$
   - 将反复出现的根因沿**三层制度化阶梯**持续升级：**Tier 3 规范/检查清单 → Tier 2 可执行 Skill → Tier 1 确定性自动化门禁**，确保系统永不为同一类根因二次付费。

---

## 实战验证背书

RatchetLoop 并非纸上谈兵的概念包装，而是从一个真实高复杂度生产级多模态 AI 评估系统（Go + Python + TypeScript + 多模态大模型 + 50 Hz 物理传感器）的持续演进工程中直接提炼而成：

- 连续稳定运行 **32 个演进 Wave**、**15 个正式验证里程碑（`MS-0001`–`MS-0015`）**；
- 产出 **161 次受控棘轮提交**，全程 **`0` 次未经授权推送**，生产 `main` 分支 **100% 零污染**；
- 跨模型对抗红队在合并前以 **0 外部费用**累计精准拦截 **72 个真实缺陷**（Phase 2 全程 **0 次回滚**）；
- 多供应商独立终身预算池精确核算至小数点后 6 位，严格零跨池挪用、零失控重试。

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
| `ratchet memory rebuild` / `recall --query ...` | 亚秒级重建 SQLite WAL+FTS5 记忆索引，召回 `<4 KB` 防过期 `MemoryBrief` |
| `ratchet loop check-plan --plan <md>` | 审计 Phase B/C 迭代蓝图（5-Whys $\ge 3$、不变量、反事实计划、$\ge 2$ 跨学科视角） |
| `ratchet loop check-evolving` | 校验 `guidelines.md <= 200L` 与 `critic_checklist.md <= 100L` 硬上限 |
| `ratchet loop mdl-score --input-json <file>` | 计算 MDL 惩罚净效用 $\Delta U_{\text{net}}$ 并输出棘轮接收/拒绝裁决 |
| `ratchet sandbox create` / `remove` / `check-cmd` | 管理短路径隔离 Worktree（先安全卸链再删除）与 Builder 命令防火墙 |
| `ratchet funnel --repo <路径> --tier all --base-ref HEAD` | 执行配置驱动的 `V0`（符号锁/测试防篡改/LOC/LF）+ `V1` 离线验证漏斗 |
| `ratchet hygiene check-staged` / `safe-gc` | 提交前防膨胀/防二进制/防密钥/防 CRLF 防火墙与安全 GC |
| `ratchet governor checkpoint-t0` / `commit-local` / `snapshot-pre-risky` / `rollback-reopt` | 严禁 `git push` 的双仓本地检查点、合规提交与保留记忆的非破坏性回滚 |
| `ratchet vote --tier major --author <作者> --ballots-json <文件>` | 密封盲投委员会计票（防自投、强制回避/替补、一票安全否决） |
| `ratchet milestone verify --id MS-0001 --token <令牌>` | 校验里程碑预检建档与 SHA-256 网关互锁令牌 |
| `ratchet gateway status` / `ratchet vcr inspect` | 查询独立预算账本余额 / 检查脱敏 VCR Cassette 录像质量 |
| `ratchet sentinel --reap-stale --rotate-runs` | 磁盘水位监测、过期 Worktree 安全清理、构建缓存配额修剪与产物轮转 |
| `ratchet decontaminate --fixture <json>` | 扫描开发测试样本是否存在 Holdout ID、SHA-256、PII 或区间指纹泄露 |

---

## 运行全量测试

```bash
python -m pytest -v
```

## 开源协议

本项目基于 [Apache License 2.0](LICENSE) 协议开源。
