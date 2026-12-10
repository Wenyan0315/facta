"""个人 AI Agent 助手 —— 命令行入口。

用法：
    python -m facta          # 默认用 deepseek 真模型
    python -m facta mock     # 用 mock 假模型（不花钱、不联网）
    python -m facta echo     # 其他测试模型（只读第一个参数）
    python -m facta doctor   # 环境自检（不启动对话）
    python -m facta demo     # 建演示工作区并以 mock 启动 Web
"""

import sys
import threading

from facta import __version__, startup

VERSION = __version__   # ADR 118 §6：真值源在 facta/__init__.py（pyproject 也从那里 dynamic 取）


def _settle_async(session, sid, ctx) -> threading.Thread:
    """收官丢后台（ADR 076 reflect 全面异步化）：标题+固化是 LLM 重活，
    不挡 /new 开新会话——旧段与新段是不同 sid 文件，结构性无竞态。

    非 daemon：退出前 main 的 finally 逐个 join，flush 语义（宁可退出慢
    几秒不丢记忆）与账单完整性（固化 token 计入 bill）由此保住。
    """

    def _run() -> None:
        from facta.orchestrator.assemble import settle_session

        print(settle_session(session, sid, ctx.store, ctx.internal_llm, flush=True))

    t = threading.Thread(target=_run)
    t.start()
    return t


def main() -> None:
    # 子命令先于 provider 解析：demo/doctor 不是模型名，别让它们掉进「未知供应商」分支
    if len(sys.argv) > 1 and sys.argv[1] == "demo":
        from facta.demo import main as demo_main

        raise SystemExit(demo_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "doctor":
        from facta.doctor import main as doctor_main

        raise SystemExit(doctor_main())

    # 重依赖延迟到子命令分发之后：`facta demo/doctor` 由轻入口处理，
    # 不 import assemble/cli 就能少付一次父进程冷启动（demo 随后 exec 新进程）。
    import logging

    from facta.cli import EXIT_NEW, run_chat
    from facta.core.llm import PROVIDER_CHOICES
    from facta.core.telemetry import verify_calls
    from facta.memory.store import Session, derive_title
    from facta.orchestrator.assemble import assemble
    from facta.orchestrator.checkpoint import heal, ledger_path, read_ledger

    # CLI 入口：配置 logging——内核库的 logger.info 在此可见（Web 由 server/app.py 配）
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    print(f"Facta v{VERSION}")

    # 命令行第一个参数 = 用哪个模型，不传默认 deepseek-flash
    # （M10 主力切换：bench 题库轨道综合 86% 第一 + ECE 0.042 最佳；
    #  python -m facta deepseek 可切回 chat 档，供应商表另有 siliconflow）
    provider = sys.argv[1] if len(sys.argv) > 1 else "deepseek-flash"
    # L23：入口先验 provider，未知值给可用清单后以 2 退出——不让
    # assemble 内部抛 ValueError 带 traceback 出去（脚本里像崩溃而非用错参数）。
    if provider not in PROVIDER_CHOICES:
        startup.exit_with(startup.unknown_provider(provider, PROVIDER_CHOICES))

    # 组装依赖（单一真值源 S2a）：账本/embedder/双链/知识库/会话仓库/工具/MCP
    # 全在 assemble 里，本入口只解析 provider 再拿结果。
    # 缺 key 属于配置问题：只捕 StartupConfigError，给一句话 + 退出码 2；
    # 其他异常照旧冒泡，别把真 bug 吞成「配置错误」。
    try:
        ctx = assemble(provider)
    except startup.StartupConfigError as exc:
        startup.exit_with(exc)

    # S8a：CLI 也住 sessions/ —— 启动接上最近聊过的那段（一段都没有就新开）。
    # 老口径的 active 固定位（MEMORY_PATH）已退役，assemble 里做一次性迁移。
    sid = ctx.store.latest() or ctx.store.create(Session())
    session = ctx.store.load(sid)
    agent = ctx.build_agent(session)   # 工厂保证人设；换新会话时跟着重造

    # P0-3（038）崩溃恢复：上次进程被杀可能在底片尾部留下「已点菜、结果没回填」的
    # 悬挂轮次——原样发给 API 直接 400。heal 按账本把每条补成合法 tool 消息
    # （有结果的原样回注，没结果的按幂等性告知模型能不能重做）。
    # 只在启动这一次做：/new 换的是全新空会话，没有残局可言。
    healed = heal(session, read_ledger(ledger_path(sid)), agent.registry)
    if healed:
        ctx.store.save(sid, session)
        print(f"[崩溃恢复] 上次中断遗留的 {healed} 条工具调用已补齐，可接着这段对话继续")

    # 多会话主循环（S1）：run_chat 归还 (会话, 退出原因)。
    #    quit/interrupt → 收官；new → 收官后另起一段。
    #    拆链（评审第 2 条）：压缩器内部调用走 summary_llm=内部链
    #    MCP 客户端只在最终退出时关闭——多会话循环期间关了，下一轮工具全死
    settles: list[threading.Thread] = []
    try:
        while True:
            session, reason = run_chat(ctx.llm, agent, session, summary_llm=ctx.internal_llm)

            # 收官（补标题 → 增量固化 → 窄写落盘）与 Web worker 共用一份实现，
            # 但已异步化（ADR 076）：保底 save 在此同步做（毫秒级，不挡 /new），
            # LLM 重活丢后台——flush=True 的「剩下全冲掉」语义不变，报告稍后打印。
            ctx.store.save(sid, session)
            settles.append(_settle_async(session, sid, ctx))
            print(f"对话历史已保存：{len(session.messages)} 条 → sessions/{sid}.json")

            if reason != EXIT_NEW:
                break

            # /new 换新对象而非原地 clear —— agent 跟着重造，所以「绝不 rebind
            # session.messages」那条纪律在这里自然消解：老口径原地清是为了迁就
            # 常驻 agent 的闭包（search_history 抓的是列表对象本身，rebind 即失明），
            # 现在闭包与会话同生共死。计划板重置与人设补种同样不再需要——
            # 新 Session 天生空板，人设由工厂保证。标题用首句派生——LLM 提炼
            # 还在后台跑，清单标签本就 fallback 首句（list_metas 同款口径）。
            print(f"「{derive_title(session)}」已收进会话清单，新会话开始")
            sid = ctx.store.create(Session())
            session = ctx.store.load(sid)
            agent = ctx.build_agent(session)
    finally:
        # 等“收尾中的会话”真正收完（flush 语义：宁可退出慢几秒不丢记忆），
        # 再关 MCP——子进程一关，后台固化的工具若还想要就没了
        for t in settles:
            t.join()
        # MCP-b/r：无论正常退出还是异常崩掉，都关掉所有工具服务器——不留孤儿进程
        for client in ctx.mcp_clients:
            client.close()

    # 打印本次会话账单（M7.5）：钱花哪了，退出一目了然
    print(ctx.ledger.bill())
    # 108：退出前交叉核验（明细账 vs 累计尺 vs call_id 唯一归属）——异常只告警不拦截
    v = verify_calls(ctx.call_ledger, ctx.ledger)
    if not v.ok:
        print(f"⚠️ 成本记账核验未通过：{v}")


if __name__ == "__main__":
    main()
