# Demo：词袋检索与语义检索

Facta 的检索有两档，默认档取决于你是否配置了 embedding。

## 词袋模式（Bag-of-Words）

- 不需要额外的 API key，也不需要安装 `[rag]`。
- 按字面词重合度匹配，适合演示与本地小语料。
- 问「RAG 是什么」能命中含「RAG」的段落，但换个说法（如「检索增强生成」）可能命中不到。
- `facta demo` 和 `mock` 模型固定走这一档。

## 语义模式

- 需要 `SILICONFLOW_API_KEY`（默认 embedding 供应商）和 `[rag]` 依赖（chromadb）。
- 按向量相似度召回，换一种说法也能找到相关内容。
- 首次启动会为已有笔记生成 embedding，可能花几分钟并产生少量费用；之后增量同步。

## 怎么判断当前是哪一档

```bash
python -m facta doctor
```

看 `Embedding / RAG` 一项：

- 「语义检索可用」= 两套 key 与 chromadb 都就绪。
- 「检索降级为词袋」= 只配了 LLM key，或没装 `[rag]`；对话仍可用，只是检索质量下降。

这也是最容易静默降级的地方，所以 doctor 把它单独列一条。
