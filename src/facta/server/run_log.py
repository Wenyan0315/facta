"""Run 明细持久化（M5 承诺件 a）：data/tasks/runs/ 下的挂账式落盘。

每个 Run 两件（延续 TaskStore 的 data/tasks/ 挂账口径）：
    <run_id>.json     元快照（原子写，TaskStore.save 同款 tmp + os.replace）
    <run_id>.jsonl    事件流（append-only，一行一事件，emit 即落盘）

存在意义：Run 明细此前只活在服务进程内（README「已知边界」表第一行）——
重启后任务卡下钻是空的。落盘后 RunStore.get/list_runs 从这里重建只读 Run，
RunDetail 的计划面板、确认卡的断线重放全部照旧工作。

写入时机（与「模型可见即已记录」的事件哲学一致）：
    Run 创建   元快照初版（title/session/task 归属就位）
    emit       事件行追加（先落盘再广播——客户端看见的事实必然已在盘上）
    finish     元快照终版（status/preview/reply_text 就位）

边界：单进程本地盘。多实例部署换外置存储（与 RunStore/TaskStore 同一取舍）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from facta import schema
from facta.core.atomic import atomic_write_json
from facta.server.run_store import RunEvent

logger = logging.getLogger(__name__)


def _valid_id(run_id: str) -> bool:
    """run_id 是 HTTP 路径进来的外部输入：只认 uuid hex（TaskStore._path 同款界碑，
    防 `../../` 路径逃逸）。非法 id 读侧当不存在（404），写侧只可能来自程序 bug。"""
    return bool(run_id) and all(c in "0123456789abcdef" for c in run_id)


class RunLog:
    """Run 明细的落盘面。root 下每 Run 一对文件；读写都以 run_id 校验打头。"""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _meta_path(self, run_id: str) -> Path:
        if not _valid_id(run_id):
            raise ValueError(f"非法 run_id：{run_id}")
        return self.root / f"{run_id}.json"

    def _events_path(self, run_id: str) -> Path:
        if not _valid_id(run_id):
            raise ValueError(f"非法 run_id：{run_id}")
        return self.root / f"{run_id}.jsonl"

    def write_meta(self, run: Any) -> None:
        """元快照原子落盘（run 用鸭子类型：只读 Run 的展示/归属字段）。

        字段显式挑（与 API to_dict 同纪律：内部线程/锁字段绝不进盘）。失败
        只告警不上抛：落盘是旁路，磁盘故障不该把正在跑的 Run 陪葬——告警
        是如实通道，主事件流（内存）照常。

        ADR 122 加法字段：mode/repo_root/steer_pending/resume——恢复器据此
        重建参数、补送未 drain 的纠偏、不无限重试。缺字段用 getattr 兜底
        （直接造 Run 的单测/旧调用方语义不变）。
        """
        meta = {
            "run_id": run.run_id,
            # ADR 125：格式版本随 Run 走（缺省当前版本；从盘上复原的旧 Run
            # 保留它创建时的版本，不被新代码改写）。
            schema.FIELD: getattr(run, "schema_version", schema.RUN_VERSION),
            "session_id": run.session_id,
            "task_id": getattr(run, "task_id", ""),
            "status": run.status,
            "title": run.title,
            "preview": run.preview,
            "reply_text": run.reply_text,
            "created_at": run.created_at,
            # 首屏进度行的最近动作（PRD prd-workbench-phase2 §3.1）：纯展示，
            # 随常规元快照顺带写，不额外加盘；旧文件缺字段由读侧兜底。
            "last_action": getattr(run, "last_action", {}),
            "mode": getattr(run, "mode", "chat"),
            "repo_root": getattr(run, "repo_root", ""),
            "steer_pending": getattr(run, "steer_lease", ""),
            "resume": {
                "policy": getattr(run, "resume_policy", "auto"),
                "attempt": getattr(run, "resume_attempt", 0),
                "from": getattr(run, "resumed_from", ""),
                "reason": getattr(run, "resume_reason", ""),
            },
        }
        try:
            path = self._meta_path(run.run_id)
            self.root.mkdir(parents=True, exist_ok=True)
            atomic_write_json(path, meta)
        except (OSError, ValueError):
            logger.warning("Run 元快照落盘失败（run_id=%s）", run.run_id, exc_info=True)

    def read_meta(self, run_id: str) -> dict | None:
        """只读元快照（不扫事件行）：恢复器与手动端点用。

        ADR 125：版本不认识 → 抛 SchemaVersionError（消息即恢复指引），不返回
        一个「看起来能读」的 dict 让调用方拿旧语义解释新数据。
        """
        try:
            path = self._meta_path(run_id)
        except ValueError:
            return None
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        schema.check(meta, kind="Run 元快照", path=path, current=schema.RUN_VERSION)
        return meta

    def write_status(self, run_id: str, status: str, reason: str = "", *, clear_steer: bool = False) -> bool:
        """收口写回：把孤儿轮的元快照改成终态 + 放弃原因（读改写，保留其余字段）。

        `interrupted` 此前只在读侧现推（run_store._from_disk），盘上一直是非
        终态；不收口的话每次启动都会重新扫到同一条孤儿。写失败返回 False，
        不影响正确性（下次启动按新近性再判一次），只是启动日志会吵。
        clear_steer=True 用于恢复起点：新 Run 已接手信箱，旧租约就地清空
        （ADR 122 §2「先写新租约、再清旧租约」）。
        """
        meta = self.read_meta(run_id)
        if meta is None:
            return False
        meta["status"] = status
        resume = meta.get("resume")
        resume = dict(resume) if isinstance(resume, dict) else {}
        resume["reason"] = reason
        meta["resume"] = resume
        if clear_steer:
            meta["steer_pending"] = ""
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            atomic_write_json(self._meta_path(run_id), meta)
        except (OSError, ValueError):
            logger.warning("Run 元快照收口失败（run_id=%s）", run_id, exc_info=True)
            return False
        return True

    def append_event(self, run_id: str, event: RunEvent) -> None:
        """事件行追加（append-only）。失败只告警不上抛，理由同 write_meta。"""
        line = json.dumps(
            {"seq": event.seq, "type": event.type, "data": event.data}, ensure_ascii=False
        )
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with open(self._events_path(run_id), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except (OSError, ValueError):
            logger.warning("Run 事件落盘失败（run_id=%s seq=%s）", run_id, event.seq, exc_info=True)

    def load(self, run_id: str) -> tuple[dict, list[RunEvent]] | None:
        """读回 (元快照, 事件序列)；不存在/非法 id 给 None（调用方 404）。

        事件行损坏（崩溃截断的半行）跳过并告警——最后半行丢掉，之前的
        明细照常可看，不因一行脏数据放弃整个 Run。
        """
        try:
            meta_path = self._meta_path(run_id)
            events_path = self._events_path(run_id)
        except ValueError:
            return None
        if not meta_path.is_file():
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        schema.check(meta, kind="Run 元快照", path=meta_path, current=schema.RUN_VERSION)
        events: list[RunEvent] = []
        if events_path.is_file():
            for raw in events_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    events.append(RunEvent(seq=int(d["seq"]), type=d["type"], data=d.get("data") or {}))
                except (ValueError, KeyError, TypeError):
                    logger.warning("Run 事件行损坏，跳过（run_id=%s）", run_id)
        return meta, events

    def list_metas(self) -> list[dict]:
        """全部元快照（/api/runs 列表合并用；事件按需另读，不为列清单全量扫 jsonl）。

        ponytail: O(N) 扫盘，个人规模（百级 Run）够用；升级路径与
        RunStore/TaskStore 同一触发信号——多实例部署换外置存储。
        """
        if not self.root.is_dir():
            return []
        out: list[dict] = []
        for p in sorted(self.root.glob("*.json")):
            try:
                meta = json.loads(p.read_text(encoding="utf-8"))
                # ADR 125：单条读不懂（版本不认识）不代表整张清单不可用——
                # 跳过并高声记日志（恢复指引在异常里），启动路径不因此中断。
                schema.check(meta, kind="Run 元快照", path=p, current=schema.RUN_VERSION)
            except (OSError, ValueError):
                logger.warning("Run 元快照损坏，跳过（%s）", p.name)
                continue
            except schema.SchemaVersionError as exc:
                schema.log_refusal("Run 清单跳过一条", exc)
                continue
            out.append(meta)
        return out
