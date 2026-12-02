# Facta 内部评审 · 第十一轮复核（2026-12-02，循环第十轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：M12 方案 A、IR-20261202-14、IR-20261202-13 登记。
> 证据：全量 `pytest` 1277 passed / 7 skipped；ruff / mypy 通过。

## 1. 一句话结论

M12 按方案 A 落地：读与搜共用一份 `_blocked_reason` 判定，对称性有了可执行的断言，
且实测搜索面没有收窄；github_bot 两处只读 status 补上同款旗标；后台线程越界写按拍板只登记。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 搜索行为不变，嵌套目录照常命中 | `test_search_still_finds_normal_nested_files` |
| UED / 交互 | 绿 | 模型拿到的错误/跳过语义一致，不再出现「读不到但搜得到」 | 对称性用例 |
| 研发 | 绿 | 1277 passed；判定收在一处，删掉了原来两份手写清单 | `files.py:_blocked_reason` |
| 架构 | 绿 | 单一真值源（029 教训的正向落实），不是给两侧各打补丁 | 同上 |
| 可靠性 / 安全 | 绿 | `.env` / `data/memory` 在搜侧也已挡死；两侧规则不会漂移 | `test_read_and_search_share_one_sensitive_fence` |
| 评测 / 可观测性 | 绿 | 台账 M12 段写清修法、用例名与「搜索面未收窄」的验证 | `docs/robustness-patrol.md` |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 M12 围栏不对称 | **已修（方案 A）** | `_blocked_reason` 唯一判定；读抛错、搜跳过；两条用例（对称 + 未收窄） |
| 方案 A 是否收窄搜索面 | **否** | `tests/test_files.py` 33 项全过（含新增）；`test_review_round.py` 无变化 |
| IR-20261202-14 github_bot status | **已修（顺手件）** | `worker.py:210,267` 加 `--no-optional-locks` |
| IR-20261202-13 后台线程越界写 | **只登记（拍板）** | 生产无「删目录方」，测试期现象；不引入线程生命周期治理 |
| M14 symlink 父目录 | **排队（M13 之后）** | 第十一批规划 §2 顺序；未动代码 |

对账结论：**2 项修复 / 1 项登记 / 1 项排队，0 回归**。

## 4. 新问题

### IR-20261202-15｜测试｜P3｜`_blocked_reason` 在搜侧对每个文件重复解析绝对路径

- 证据：`_iter_searchable_text` 每命中一个文件就调一次 `_blocked_reason`，后者对
  `_BLACKLIST_DIRS` 里的绝对路径条目做一次 `relative_to(root)`。
- 影响：纯性能，量级很小（清单条目个位数）；实测全量测试耗时未变化。
- 建议：不优化。若将来扫描面扩大（比如放开 .venv），再考虑把归一后的清单一
  在遍历前算一次。

### IR-20261202-16｜安全｜P3｜`_blocked_reason` 只做相对路径判定，搜侧没有 resolve

- 证据：搜侧遍历产物天然在 `root` 内，故不 resolve；但如果 root 内部有 symlink
  指向外部，`rglob` 会穿过去，`rel` 仍是内部相对路径——不会被判越界。
- 影响：与改动前同（原实现也不 resolve），未新增暴露面；但读侧 resolve 后会拒，
  两侧在 symlink 场景下仍不完全对称。
- 建议：登记。真正要封需在遍历时 `resolve()` 并判 `is_relative_to(root)`，
  成本是每文件一次 resolve；等出现 symlink 逃逸的真实需求再做。

## 5. 待验证假设

1. symlink 场景下的搜/读不对称是否可被利用（IR-20261202-16）。
2. IR-13 的测试期告警是否会在 CI 上偶发（目前只在本地 run 4 出现一次）。
3. M13 的 confirm 异常兜底是否影响现有收官用例。

## 6. 下轮三件事

1. 巡检 M13：`_finish_plan` 的 confirm 异常未兜底（本轮唯一中危项）。
2. 巡检 M14：`_write_file` symlink 父目录先建（排在 M13 之后）。
3. IR-20261202-16：登记 symlink 不对称（不排开发）。
