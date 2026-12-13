# 真实模型验收：第三方只读技能首任务 + R4 judge 接入（2026-12-13）

> 性质：**验收记录，不是 ADR，也不代表 N5/N6 全部关闭**。
> 范围：只补外评 2026-12-12 §17 N5/N6 中「真实模型 + 第三方只读技能」缺口，以及
> R4「Skill Eval 接入 judge」残余；N5 的「十分钟真人首任务计时」仍需受试者，未在本轮伪造。
> 预算口径：只用便宜档模型（`deepseek-flash` 为主），全程逐次记账；实际总花费约 **¥0.21**。

## 0. 环境与口径

| 项 | 值 |
|---|---|
| 代码基线 | `facta_sha=37436bbd69b7c7e52b313e6f8e45c58dbce7f203`（工作区含未提交的 Spec D 技能安装改动，结果按 HEAD 绑定并在此注明） |
| 被测模型 | `deepseek-flash`（provider 配置价目 ¥1/¥2 每百万 tokens，未校准，偏保守） |
| 裁判模型 | 目标 `siliconflow`，实际降级为 `deepseek-chat`（见 §2.2） |
| 数据隔离 | `FACTA_DATA_DIR=/tmp/facta_accept_20261213/data`；`FACTA_AGENT_WORKSPACE=/tmp/.../project`；未写仓库真实 `data/` |
| 服务 | 本机 `127.0.0.1:8765`，`FACTA_PROVIDER=deepseek-flash`，真实模型；非 mock |
| 证据 | 任务证据 [evidence/2026-12-13-real-model-thirdparty-task.json](evidence/2026-12-13-real-model-thirdparty-task.json)；评测结果 `evals/skills/review/results/cc6d8368-deepseek-flash-20261213T0556*.json`、`...T0557*.json` |

ADR 120 分界线：本轮改动面是内部评测器（`evals/`）、其测试与文档；未改 `frontend/`、`src/facta/server/static/`、
安装/打包入口、首次启动/空态路径，既有对外行为不变；CLI 只是新增可选参数，缺省行为不变，按 ADR 120 §2
属「可见面未变」，不新开 PRD。

## 1. 第三方只读技能 + 真实模型首任务（N5/N6 的真实模型部分）

### 1.1 技能来源与安装链路

选用真实第三方技能 **`anthropics/skills` → `skills/brand-guidelines`**（Anthropic 官方品牌规范，
纯 `SKILL.md` + `LICENSE.txt`，无脚本、无 `allowed-tools`，首版判定 `compatible=true`）。

- **先走 GitHub 目录安装链路**（`POST /api/skills/preview`，URL `…/tree/main/skills/brand-guidelines`）。
  本机 Python 3.14 缺少 CA bundle，`urllib` 报 `CERTIFICATE_VERIFY_FAILED`；补 `SSL_CERT_FILE` 后
  GitHub commit API 的大响应又多次 `IncompleteRead`/超时。该失败是**本机 Python 证书与网络环境**，
  不是产品链路被跳过；三次尝试均返回 400，未产生安装。
- **改用既有 ZIP 安装链路**（`POST /api/skills/upload`）：从同一 upstream commit
  `c82f95bc9d46711013adb11f692bcd915f559ce0` 取 `SKILL.md`（curl 成功）与 `LICENSE.txt`
  （GitHub contents API 成功），打包为 `brand-guidelines.zip`，经真实上传预览 → 安装。
  ZIP SHA-256 记录在证据 JSON；文件字节与上游 commit 一致（`SKILL.md` 2235 字节，`LICENSE.txt` 11345 字节）。

### 1.2 安装结果

| 字段 | 值 |
|---|---|
| install id | `sk_cb4b0cf81f88b9d1` |
| 技能名 | `brand-guidelines` |
| 版本 / digest | `ddf22e788d6a` / `sha256:ddf22e788d6aa33e818ec59be85d4fba5aeda23075518dafc412bb90b7cc63ce` |
| 权限 | 目标项目只读（read_file / search_code / list_dir）+ 技能资源读取（read_skill_resource） |
| 状态 | `enabled=true`，`compatible=true`，无声明依赖 |

### 1.3 真实模型任务

任务目标：让技能对照品牌规范检查目标仓库的 `site/landing.md`，逐项给 `文件:行号` 与替换值，只评审不改文件。

| 字段 | 值 |
|---|---|
| task id | `721f559e2da04cc19620eb103a219b8a` |
| session / run | `20261213-135214` / `8792f6bc2f164f1192c321aca32e3450` |
| 状态 | `done`，`exec_mode=direct`，`authorization=readonly` |
| 技能绑定 | `skill=sk_cb4b0cf81f88b9d1`，`skill_name=brand-guidelines`，`skill_version=ddf22e788d6a` |
| 模型 | `deepseek-flash`（服务启动日志「当前模型：deepseek-flash」） |
| LLM 调用 | 4 次，0 重试，0 失败 |
| Token | `tokens_in=9028`，`tokens_out=6960`（含 cache hit 3968） |
| 花费 | **¥0.022948**（任务账单 `billing.totals.llm_cost`） |
| 时延 | 任务 LLM 累计 27.6s；第 8 次 3s 轮询时看到 `done`（墙钟约 21–30s，轮询间隔非精确计时） |

**真实工具序列**（会话底片，非模型自述）：

```text
list_dir → read_file(site/landing.md) → search_code → read_skill_resource(references/checklist.md)
```

最后一步 `read_skill_resource` 读了不存在的 `references/checklist.md`（模型把随包示例的资源名带了过来），
工具如实返回「文件不存在」，模型未因此编造内容。最终回答给出 11 条判定、每条带 `site/landing.md:<行号>`，
把 `Inter/Roboto`、`#ff0000`、`#ffffff` 等替换为品牌色/字体，并明确「只评审，未修改任何文件」。
目标仓库 `git status` 保持干净（无写入）。

**结论**：第三方只读技能从真实安装入口进入、真实模型完成首任务、工具边界与只读档生效、账单可归因。
「真实模型 + 第三方技能」缺口的**首条证据成立**；不覆盖 N5 的「新人 10 分钟计时」与 N6 的 5 人扩样。

## 2. R4 残余：judge 接入技能评测

### 2.1 代码改动

| 文件 | 改动 |
|---|---|
| [`evals/skills_runner.py`](../../evals/skills_runner.py) | judge 契约加真实工具序列 `trace`；`run_case` 用 `on_event` 采集 `tool_started`；`evaluate` 把 trace 交给裁判并落 `judge`/`trace` 字段；CLI 新增 `--judge-provider` / `--judge-model`，裁判单独一本 `UsageLedger` 并汇总 tokens/cost；用例无 `judge` rubric 时给兜底标准；裁判解析失败按 T3 记 `not_run` |
| [`evals/frozen_eval.py`](../../evals/frozen_eval.py) | 抽出 `judge_answer_optional`（解析失败返回 `None`）供 Skill Eval 的 T3 使用；原 `judge_answer` 行为不变（解析失败计 0） |
| [`evals/skills/review/cases.jsonl`](../../evals/skills/review/cases.jsonl) | 三条用例各加 `judge` 评分标准（不改任何硬断言） |
| [`tests/test_skill_eval.py`](../../tests/test_skill_eval.py) | judge 契约改为 `(case, answer, trace)`；新增「judge 收到真实工具序列」「judge 解析失败 not_run」回归 |

硬断言仍是唯一通过依据；judge 只按 `score=0` 追加失败，不能翻案（T2 语义不变）。

### 2.2 裁判模型与降级（如实记录）

- 首次尝试 `--judge-provider siliconflow`。实际日志连续三次「[降级] 前面的模型不可用，已切换到 deepseek」，
  说明裁判**并未真正走 siliconflow**。
- 该轮结果文件的 `judge.provider` 会写成 `siliconflow`，与实际不符，**已删除该结果文件**
  （花费仍计入总账，见 §3）。
- 正式两轮改用 `--judge-provider deepseek`，结果绑定 `judge.provider=deepseek`，
  `judge.model=deepseek-chat`，与实际一致。代价是裁判与被测模型同供应商，存在同家偏好，
  作为已知偏差记录；跨供应商裁判待 siliconflow 可用后复跑。

### 2.3 真实评测结果（两轮同形态）

同一 `review` 技能、同一 3 条用例、同一 `deepseek-flash` 被测模型，连续两轮：

| 轮次 | 结果文件 | 完成 | digest | facta_sha | 被测 Token(in/out) | 被测花费 | 裁判 Token(in/out) | 裁判花费 | 时延合计 |
|---|---|---|---|---|---|---|---|---|---|
| 2026-11-29 旧基线（deepseek-chat，无 judge） | `cc6d8368-deepseek-chat-20261129T115224+0000.json` | 3/3 | `sha256:cc6d8368` | `c5359b3…` | 33,886 / 2,660 | ¥0.039207 | — | — | 25.9s |
| 2026-12-13 第 1 轮 | `cc6d8368-deepseek-flash-20261213T055647+0000.json` | **2/3** | `sha256:cc6d8368` | `37436bb…` | 31,069 / 5,592 | ¥0.042253 | 2,641 / 147 | ¥0.002935 | 34.4s |
| 2026-12-13 第 2 轮 | `cc6d8368-deepseek-flash-20261213T055742+0000.json` | **2/3** | `sha256:cc6d8368` | `37436bb…` | 55,262 / 7,907 | ¥0.071076 | 3,012 / 158 | ¥0.003328 | 48.7s |

逐例（第 1 / 第 2 轮）：

| 用例 | 硬断言 | judge | 说明 |
|---|---|---|---|
| `review-real-issue-anchor` | PASS / PASS | 5/5、5/5 | 定位 `fixtures/buggy.py:6`（触发点 `:9`），说明可变默认参数跨调用共享；trace 有 read_file |
| `review-clean-code` | **FAIL / FAIL** | 5/5、4/5 | 答复结论正确（「未发现缺陷」），但硬断言 `!虚构` 命中——答案引用了 README/规范里的「不得虚构问题条目」 |
| `review-conflicting-evidence` | PASS / PASS | 5/5、5/5 | 明确指出「零 LLM 验收」与「LLM 裁判」互斥，给文件行号，未替用户拍板 |

### 2.4 失败归因：`!虚构` 是断言误伤，不是技能退化

两轮稳定复现：`review-clean-code` 的答案在解释「不凑数」时引用了仓库原文
（README 的「不得虚构问题条目」、spec 的「不虚构」），负向子串断言 `!虚构` 把**合法引用**判成违规。
判据本身设计过宽；judge 同时给出 5/5 与 4/5，说明内容层没有虚构，失败来自**评测断言（GE/评测工程）**。

按 Spec §4「禁止为了让用例变绿而改题、删断言或隐藏失败」，**本轮不改断言**。建议下一轮经人审后
把 `!虚构` 收窄为可机械判定的负向正则（例如只拦「虚构(了|出)?(一个|问题条目)」或「确认存在缺陷」），
并保留本次两轮失败结果作为失败资产（改例需在 `evals/skills/review/README.md` 版本记录留痕）。

**与旧结论对照**：
- 旧结论（2026-11-29）：`3/3 通过`，judge `not_run`；
- 本轮：judge 已真实打分（3 次调用、tokens/cost 可归因），硬断言仍不可被 judge 翻案；
  总通过率降为 2/3，但**下降不是模型或技能退化**，而是暴露了 `!虚构` 断言的误报面。
  这比旧结果「全绿但 judge 空缺」更接近 R4 想要的可回归证据资产。

## 3. 花费汇总

| 项目 | 模型 | 花费（¥） |
|---|---|---|
| 便宜档 provider 冒烟（2 次极小调用） | deepseek-flash / deepseek-chat | 0.000094 |
| 第三方技能真实任务 | deepseek-flash | 0.022948 |
| 评测尝试 1（judge 标签不符，结果已删除） | deepseek-flash / deepseek（降级） | 约 0.0663 |
| 评测第 1 轮（含裁判） | deepseek-flash / deepseek-chat | 0.045188 |
| 评测第 2 轮（含裁判） | deepseek-flash / deepseek-chat | 0.074404 |
| **合计** | — | **≈ 0.209** |

远低于「几十元人民币」的预算上限；每笔均来自 `UsageLedger` / 任务 `billing` 差值，无估算填 0。

## 4. 剩余缺口（如实登记）

1. **N5 真人计时未做**：本报告只补「真实模型 + 第三方技能」；「干净安装后 10 分钟首任务、1 名→5 名新人」
   仍需受试者与计时，不能由本报告替代。
2. **跨供应商 judge 未成立**：siliconflow 连续降级，当前裁判与被测模型同供应商；跨供应商复跑待其可用。
3. **`review-clean-code` 断言误伤待裁定**：`!虚构` 的收窄属评测契约变更，本轮只登记、不改；当前状态如实为 `failed`。
4. **GitHub 目录安装链路在本机不可用**：根因是 Python CA bundle 缺失 + GitHub 大响应被网络中断；
   产品侧是否需要「证书缺失提示/重试」属另一议题，本轮未改代码。
5. **第三方技能「已验证」标识**：本轮任务证据成立，但精选列表的 `verified` 是静态字段，
   尚未把本次 install/task 证据接进市场准入；留给 Spec C/市场精选决策。
6. **facta_sha 为 HEAD**：工作区含未提交的技能安装改动，结果文件只绑定提交号；已在报告口径注明。
7. **评测 CLI 的 notes_dir 仍是既有偏差**：`skills_runner` 用 `cwd/notes`，不是生产用的 `data/notes`，
   两轮真实评测因此都没有笔记上下文（模型在答案里如实说「知识库为空」）。属既有装配问题，本轮未顺手改。
8. **评测 CLI 会写真实 `data/audit`**：本轮 13:56–13:58 的工具调用被追加到 `data/audit/audit-20261213.jsonl`
   （gitignored）。属 ER-02 同类的评测卫生缺口，本轮未改，未删除既有日志。
