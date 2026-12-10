"""Run the labelled Breakout retrieval regression set without a model call."""
from server.studio.rules import EXAMPLES, HANDBOOK, Handbook


QUESTIONS = [
    (EXAMPLES[0], ["1.1"]), (EXAMPLES[1], ["1.2"]), (EXAMPLES[2], []),
    ("同一个砖块重复触发", ["1.1"]), ("两块砖得几分", ["1.2"]),
    ("球拍怎么走", ["2"]), ("挡板向左向右", ["2"]),
    ("重开后分数呢", ["3"]), ("新一局清零吗", ["3"]),
    ("挡板怎么动，重开会怎样", ["2", "3"]), ("游戏有几条命", []), ("背景音乐能关吗", []),
]


if __name__ == "__main__":
    book = Handbook(HANDBOOK.read_text(encoding="utf-8"))
    failures = 0
    passage_chars = 0
    for question, expected in QUESTIONS:
        hits = book.search(question)["hits"]
        ids = [hit["id"] for hit in hits]
        ok = set(expected) <= set(ids) if expected else not hits
        failures += not ok
        passage_chars += sum(len(hit["quote"]) for hit in hits)
        print(f"{'通过' if ok else '失败'}  {question}  →  {', '.join(ids) or '无命中'}")
    print(f"前三条覆盖或正确无命中 {len(QUESTIONS)-failures}/{len(QUESTIONS)}。"
          f"规则原文字符总数：整册 {len(book.source)*len(QUESTIONS)}，检索段落 {passage_chars}。")
    raise SystemExit(bool(failures))
