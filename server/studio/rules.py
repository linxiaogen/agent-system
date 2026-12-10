"""Section-level retrieval over the exact handbook frozen for a Breakout run."""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path
from uuid import uuid4

from langchain_core.messages import HumanMessage, SystemMessage

HANDBOOK = Path(__file__).with_name("assets") / "rules.md"
CHECK_IDS = {"1.1": "same-brick", "1.2": "distinct", "2": "keyboard", "3": "restart"}
EXAMPLES = ("连续两帧碰到同一块砖，该得多少分？", "两块不同的砖一共得多少分？", "穿透球有分数倍率吗？")
# Normalise vocabulary, then index adjacent Chinese characters. Keep the source untouched.
ALIASES = {
    "同一块砖": ("同一块砖头", "同一块积木", "同一个砖块", "同一砖块", "同一块", "同砖", "同一块砖"),
    "两块不同": ("两块不一样", "两块砖", "两颗砖", "两个砖块", "不同的两块", "两块不同"),
    "连续两帧": ("连续撞两次", "重复碰撞", "重复触发", "重复计分", "连续两帧"),
    "计分": ("多少分", "算几次分", "得几分", "得分", "加分", "打分", "计分"),
    "移动": ("怎么走", "控制方向", "挪动", "移动"),
    "挡板": ("球拍", "板子", "挡板"),
    "重新开局": ("重开", "新一局", "再开一局", "重新开始", "重置", "重新开局"),
    "归零": ("清零", "清空", "归零"),
}
NORMAL = {alias: term for term, aliases in ALIASES.items() for alias in aliases}
ALIAS_RE = re.compile("|".join(("(?<!不)同砖" if term == "同砖" else re.escape(term))
                               for term in sorted(NORMAL, key=len, reverse=True)))


def fingerprint(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def tokens(text: str) -> set[str]:
    normalized = ALIAS_RE.sub(lambda m: NORMAL[m[0]], text.lower())
    words = {"砖块"} if "砖" in normalized else set()
    for part in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", normalized):
        if part.isascii():
            words.add(part)
        else:
            words.update(part[i:i+2] for i in range(len(part)-1))
    return words


class Handbook:
    def __init__(self, source: str):
        self.source = source
        self.revision = fingerprint(source)
        self.sections = {}
        lines = source.splitlines()
        headings = [(i, match) for i, line in enumerate(lines)
                    if (match := re.fullmatch(r"## ([\d.]+) (.+)", line))]
        self.index = {}
        for n, (start, heading) in enumerate(headings):
            end = headings[n+1][0] if n+1 < len(headings) else len(lines)
            while end > start+1 and not lines[end-1].strip():
                end -= 1
            key, title = heading.groups()
            if key in self.sections:
                raise ValueError("规则章节编号重复")
            quote = "\n".join(lines[start:end])
            self.sections[key] = dict(id=key, title=title, start=start+1, end=end, quote=quote,
                                      check_id=CHECK_IDS.get(key))
            # Count tokens per line so repeated concepts and headings contribute to term frequency.
            self.index[key] = Counter(word for line in [title, *lines[start+1:end]] for word in tokens(line))

    def search(self, question: str) -> dict:
        query = tokens(question)
        count = len(self.index)
        mean_len = sum(idx.total() for idx in self.index.values()) / max(1, count)
        scores = {}
        for key, idx in self.index.items():
            score = 0.0
            for term in query.intersection(idx):
                df = sum(term in other for other in self.index.values())
                idf = math.log1p((count-df+0.5)/(df+0.5))
                norm = 0.25 + 0.75 * idx.total()/max(1, mean_len)
                weight = 0.35 if term in {"分数", "的砖"} else 1.0
                score += weight * idf * idx[term]*2.2/(idx[term]+1.2*norm)
            if score >= 0.88:
                scores[key] = score
        hits = [dict(**self.sections[key], score=round(scores[key], 3))
                for key in sorted(scores, key=scores.get, reverse=True)[:3]]
        return dict(query_id=uuid4().hex, question=question, revision=self.revision, hits=hits)


def grounded_answer(search: dict, selection: dict) -> dict:
    """Render only passages selected from this question's authoritative hits."""
    hits = {hit["id"]: hit for hit in search["hits"]}
    ids = selection.get("citations")
    if not isinstance(ids, list) or not all(isinstance(key, str) and key in hits for key in ids):
        ids = []
    ids = list(dict.fromkeys(ids))
    return {"citations": ids, "partial": bool(ids) and selection.get("complete") is not True}


async def model_answer(search: dict, model) -> tuple[dict, dict]:
    if not search["hits"]:
        return grounded_answer(search, {}), {}
    prompt = ("你在回答打砖块规则问题。只选择能够直接回答问题的条款，排除仅关键词相似的条款。"
              "返回 JSON 对象，包括 citations（所选条款 id 数组）和 complete（是否覆盖问题的全部规则）。"
              "未知机制不要推断，无依据返回空数组。界面会从所选条款摘录原文，另外展示代码验收。")
    payload = {"question": search["question"], "passages": [
        {"id": h["id"], "text": h["quote"]} for h in search["hits"]]}
    reply = await model.ainvoke([SystemMessage(prompt), HumanMessage(json.dumps(payload, ensure_ascii=False))])
    text = reply.text.strip()
    try:
        selection = json.loads(re.sub(r"^\x60\x60\x60(?:json)?\s*|\s*\x60\x60\x60$", "", text))
    except ValueError:
        selection = {}
    answer = grounded_answer(search, selection if isinstance(selection, dict) else {})
    return answer, {"usage": reply.usage_metadata or {},
                    "model": reply.response_metadata.get("model_name") or getattr(model, "model_name", None)}
