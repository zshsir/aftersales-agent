"""政策条款检索：BM25 + 品类过滤。

为什么不用向量检索：
演示与交付环境里往往没有可用的 Embedding 服务，而售后政策的答案高度依赖
"条款原文"，向量召回容易把「7 天无理由」和「15 天换货」混为一谈。
BM25 对中文条款这类短文本的召回足够，且零外部依赖、结果可解释（能给出命中词）。
检索层做了接口抽象，生产环境可替换为 pgvector / ES，上层 Agent 无需改动。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

CJK = r"[\u4e00-\u9fff]"


def tokenize(text: str) -> list[str]:
    """中文按二元组切分，英文数字按词切分。不引入分词库，避免额外依赖。"""
    tokens: list[str] = []
    for run in re.findall(f"{CJK}+", text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    tokens.extend(w.lower() for w in re.findall(r"[a-zA-Z0-9]+", text))
    return tokens


@dataclass(frozen=True)
class Clause:
    code: str
    title: str
    category: str
    content: str
    applies_to: str


@dataclass(frozen=True)
class Hit:
    clause: Clause
    score: float
    matched: list[str]


class BM25Index:
    """内存 BM25 索引。政策条款数量在百级以内，全量载入足够。"""

    def __init__(self, clauses: list[Clause], k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.clauses = clauses
        self.docs = [tokenize(f"{c.title} {c.content}") for c in clauses]
        self.doc_len = [len(d) for d in self.docs]
        self.avg_len = (sum(self.doc_len) / len(self.doc_len)) if self.docs else 0.0

        self.tf: list[dict[str, int]] = []
        df: dict[str, int] = {}
        for doc in self.docs:
            counter: dict[str, int] = {}
            for t in doc:
                counter[t] = counter.get(t, 0) + 1
            self.tf.append(counter)
            for t in counter:
                df[t] = df.get(t, 0) + 1

        n = len(self.docs)
        self.idf = {
            t: math.log(1 + (n - freq + 0.5) / (freq + 0.5)) for t, freq in df.items()
        }

    def search(self, query: str, k: int = 3, category: str | None = None) -> list[Hit]:
        q_tokens = tokenize(query)
        if not q_tokens:
            return []

        scored: list[tuple[float, int, list[str]]] = []
        for i, counter in enumerate(self.tf):
            clause = self.clauses[i]
            if category and clause.category != category:
                # 品类不匹配不直接丢弃，降权处理：用户可能问的是跨品类规则
                penalty = 0.45
            else:
                penalty = 1.0

            score = 0.0
            matched: list[str] = []
            dl = self.doc_len[i] or 1
            for t in set(q_tokens):
                freq = counter.get(t, 0)
                if not freq:
                    continue
                idf = self.idf.get(t, 0.0)
                denom = freq + self.k1 * (1 - self.b + self.b * dl / (self.avg_len or 1))
                score += idf * freq * (self.k1 + 1) / denom
                matched.append(t)
            if score > 0:
                scored.append((score * penalty, i, matched))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            Hit(clause=self.clauses[i], score=round(s, 4), matched=m)
            for s, i, m in scored[:k]
        ]
