"""运行时落盘结构的版本契约（ADR 125）。

运行时数据（会话 / 任务 / Run 元快照 / 审批档 / checkpoint 账本 / 子任务记录）
是「文件即真值源」：升级后旧文件靠代码碰巧还读得懂来兼容，没有版本字段就
无从判断「这份文件是哪个语义写的」。本模块给这几类结构一个统一的版本约定：

- **写**：写入者永远写当前版本（各结构的 `*_VERSION`）。
- **读**：缺字段 = 历史 v1（兼容优先：存量文件一个字节不改也能读）；等于当前
  版本 = 正常读；其余版本一律**拒绝**（`SchemaVersionError`），不按现状猜。
  迁移只能是「读适配 + 内存回填」，不改写原文件——见 ADR 125 §3。
- **严格模式**（`FACTA_SCHEMA_STRICT=1`，默认关）：缺版本字段的老文件也拒绝，
  用来确认「数据目录里还剩多少未版本化文件」；默认行为与今天逐字节一致。
- **在飞对象钉版本**：Task / Run / 子任务记录的版本随对象走（读盘拿到什么版本，
  回写就还是什么版本），升级后的新代码不会把旧现场改写成新语义。

版本号是契约，不是装饰：提升某个 `*_VERSION` 之前必须同时登记该结构从旧版本
到新版本的读迁移（本模块 `check` 的 `migrate` 参数），否则旧数据会被拒绝读取。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# 落盘字段名。历史会话文件用的是 `version`（见 LEGACY_VERSION_FIELD）——
# 只做读取别名，不再写出。
FIELD = "schema_version"
LEGACY_VERSION_FIELD = "version"

# 严格模式开关：只收紧「缺版本字段」这一条，默认关（兼容优先）。
STRICT_ENV = "FACTA_SCHEMA_STRICT"

# 各运行时结构的当前版本。彼此独立演进：改哪一类就提哪一个。
SESSION_VERSION = 1
TASK_VERSION = 1
RUN_VERSION = 1          # data/tasks/runs/<run_id>.json 元快照
APPROVAL_VERSION = 1     # data/approvals.json（整档，不是单项）
LEDGER_VERSION = 1       # data/checkpoints/<sid>.jsonl（文件级，标在 run 行）
SUBTASK_VERSION = 1      # data/tasks/subtasks/<id>/record.json


class SchemaVersionError(RuntimeError):
    """数据格式版本不可解释：拒绝读取（不静默猜），消息即恢复指引。

    继承 RuntimeError 而非 ValueError：会话清单等处把 ValueError 当「坏文件，
    跳过」的既有语义不能被版本拒绝悄悄复用（那是静默，不是拒绝）。
    """


def strict_enabled() -> bool:
    """严格模式是否开启（只认显式真值，非法值按关处理——与 FACTA_* 家规一致）。"""
    return os.environ.get(STRICT_ENV, "").strip().lower() in ("1", "true", "on", "yes")


def log_refusal(what: str, exc: Exception) -> None:
    """把一次版本拒绝记进日志：一条人话（含恢复指引），不带堆栈。

    拒绝是护栏不是故障——堆栈只会把「该怎么做」淹掉。集合扫描路径（会话/Run/
    任务清单、子任务 reconcile）用它「跳过一条但让人看见」。
    """
    logger.error("%s：%s", what, exc)


def _refuse_newer(kind: str, version: int, current: int, path: Path) -> SchemaVersionError:
    return SchemaVersionError(
        f"{kind}数据的 schema_version={version}，高于本程序支持的 {current}（{path}）。"
        f"这份数据由更新版本的 facta 写入，按旧语义猜读会得出错误结论，已拒绝读取。"
        f"处置：升级 facta 到写它的版本后重试；若必须用当前版本运行，"
        f"先从升级前的备份恢复该文件，或把它移出数据目录（本程序不会改写它）。"
    )


def _refuse_older(kind: str, version: int, current: int, path: Path) -> SchemaVersionError:
    return SchemaVersionError(
        f"{kind}数据的 schema_version={version}，低于本程序支持的 {current}（{path}），"
        f"且没有登记 v{version}→v{current} 的读迁移，无法按现状解释。"
        f"处置：用写它的旧版本完成一次正常写入后再升级，或从升级前的备份恢复该文件；"
        f"迁移只做读适配与内存回填，不改写原文件。"
    )


def _refuse_missing(kind: str, current: int, path: Path) -> SchemaVersionError:
    return SchemaVersionError(
        f"{kind}数据缺少 {FIELD} 字段（{path}），且严格模式已开启（{STRICT_ENV}=1）："
        f"未声明版本的数据一律拒绝读取。处置：取消该环境变量即可按 v{current} 兼容读取"
        f"（下一次正常写入会自动补上版本字段）。"
    )


def check(
    raw: Mapping[str, Any],
    *,
    kind: str,
    path: Path,
    current: int,
    legacy_field: str = "",
) -> int:
    """读并校验一条落盘数据的版本，返回**可用于解释这份数据**的版本号。

    - 缺字段：默认模式按 v1（历史格式）读；严格模式下拒绝。
    - 等于 current：直接可用。
    - 高于 current：拒绝（数据比程序新，旧语义解释不了）。
    - 低于 current：拒绝——**当前没有任何登记过的读迁移**（全仓只有 v1）。
      将来提升版本时，在读侧加显式迁移（`dict → dict`，只做读适配与内存回填）
      并让它把旧版本纳入支持集；在那之前这里就是缺口的显式落点。

    legacy_field：历史字段名（会话文件早期写 `version`），只用于读别名。
    """
    declared = raw.get(FIELD)
    if declared is None and legacy_field:
        declared = raw.get(legacy_field)
    if declared is None:
        if strict_enabled():
            raise _refuse_missing(kind, current, path)
        return 1
    if isinstance(declared, bool) or not isinstance(declared, int):
        raise SchemaVersionError(
            f"{kind}数据的 {FIELD} 不是整数（{path}：{declared!r}），无法判断格式版本，已拒绝读取。"
            f"处置：从备份恢复该文件，或用写它的版本重跑一次写入。"
        )
    if declared == current:
        return declared
    if declared > current:
        raise _refuse_newer(kind, declared, current, path)
    raise _refuse_older(kind, declared, current, path)
