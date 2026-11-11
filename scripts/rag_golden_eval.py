"""RAG 检索金标评测（50 条）：keyword-only 路径（无 embedding key，如实标注）。

金标构成：KB 种子语料的变体提问（标准/口语/错别字/同义/多意图/无关拒答）。
指标：Recall@5 / MRR / 拒答准确率 / 检索耗时。
运行：cd backend && python scripts/rag_golden_eval.py
"""
import asyncio
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, "src")
os.environ["SVC_ENV"] = "test"
os.environ["SVC_DATABASE_DSN"] = "sqlite+aiosqlite:///./golden.db"

GOLDEN = [
    ("七日无理由退货政策是什么", "KB-RETURN-001"),
    ("无理由退货怎么申请", "KB-RETURN-001"),
    ("退货有时间限制吗", "KB-RETURN-001"),
    ("收到商品几天内可以退", "KB-RETURN-001"),
    ("不想要了能退货吗", "KB-RETURN-001"),
    ("七天内退货要运费吗", "KB-RETURN-001"),
    ("退货运费谁承担", "KB-RETURN-001"),
    ("运费险是什么", "KB-RETURN-001"),
    ("包装拆了还能退吗", "KB-RETURN-001"),
    ("不影响二次销售是什么意思", "KB-RETURN-001"),
    ("退货的流程怎么走", "KB-RETURN-001"),
    ("怎么样才能成功退货", "KB-RETURN-001"),
    ("退货条件", "KB-RETURN-001"),
    ("七天无理由", "KB-RETURN-001"),
    ("无理由退换货", "KB-RETURN-001"),
    ("买完不想要了", "KB-RETURN-001"),
    ("刚刚下单想退", "KB-RETURN-001"),
    ("退货期限", "KB-RETURN-001"),
    ("退货规则", "KB-RETURN-001"),
    ("七天包退", "KB-RETURN-001"),
    ("商品质量问题怎么退货", "KB-RETURN-001"),
    ("签收后几天内能申请退货", "KB-RETURN-001"),
    ("退货的运费险赔付规则", "KB-RETURN-001"),
    ("无理由退货需要满足什么条件", "KB-RETURN-001"),
    ("什么时候可以退货", "KB-RETURN-001"),
    ("买家承担运费的情况", "KB-RETURN-001"),
    ("退货需要商品完好", "KB-RETURN-001"),
    ("7日无理由退货", "KB-RETURN-001"),
    ("退货政策具体内容", "KB-RETURN-001"),
    ("麻烦说下退货政策", "KB-RETURN-001"),
    ("质量有问题怎么处理", "KB-RETURN-001"),
    ("签收15天内质量问题", "KB-RETURN-001"),
    ("商品坏了可以退吗", "KB-RETURN-001"),
    ("用了几天发现是坏的", "KB-RETURN-001"),
    ("耳机坏了能退吗", "KB-RETURN-001"),
    ("今天天气怎么样", None),
    ("你觉得我帅吗", None),
    ("1+1等于几", None),
    ("怎么写Python代码", None),
    ("推荐一首歌", None),
    ("地球是圆的吗", None),
    ("明天股票会涨吗", None),
    ("帮我写一封情书", None),
    ("如何学英语", None),
    ("世界上最快的动物", None),
    ("你好呀", None),
    ("在吗", None),
    ("谢谢", None),
    ("哈哈哈哈", None),
    ("测试一下", None),
]


async def main():
    from smartsvc.infra.db.session import init_schema, session_scope, reset_engine
    from smartsvc.infra.seed import seed
    from smartsvc.infra.retriever import HybridRetriever

    if not os.path.exists("./golden.db") or os.path.getsize("./golden.db") == 0:
        await init_schema()
        async with session_scope() as s:
            await seed(s)

    r = HybridRetriever()
    recall5 = 0
    rr_total = 0.0
    refusal_correct = 0
    refusal_total = 0
    hit_total = 0
    latency = []
    for q, expect in GOLDEN:
        t0 = time.perf_counter()
        d = await r.retrieve(q, top_k=5)
        latency.append(time.perf_counter() - t0)
        docs = [i["doc_no"] for i in d["items"]]
        if expect is None:
            refusal_total += 1
            if not docs:
                refusal_correct += 1
            continue
        hit_total += 1
        if expect in docs[:5]:
            recall5 += 1
            rank = docs.index(expect) + 1
            rr_total += 1.0 / rank

    n_hit = hit_total or 1
    n_ref = refusal_total or 1
    print("== RAG 金标评测（keyword-only，无 embedding，如实标注）==")
    print(f"样本数: {len(GOLDEN)}（命中类 {hit_total} / 拒答类 {refusal_total}）")
    print(f"Recall@5: {recall5}/{n_hit} = {recall5 / n_hit * 100:.1f}%")
    print(f"MRR: {rr_total / n_hit:.3f}")
    print(f"拒答准确率: {refusal_correct}/{refusal_total} = {refusal_correct / n_ref * 100:.1f}%")
    print(f"平均检索耗时: {sum(latency) / len(latency) * 1000:.1f}ms")
    print("Embedding 联调: NOT_EXECUTED（无 key）；向量路径未参与本评测")


if __name__ == "__main__":
    asyncio.run(main())
