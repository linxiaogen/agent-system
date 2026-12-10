"""Generate the public offline reading examples with the actual local retriever."""
import json
from pathlib import Path

from server.studio.rules import EXAMPLES, HANDBOOK, Handbook, grounded_answer


def examples():
    book = Handbook(HANDBOOK.read_text(encoding="utf-8"))
    items = []
    for n, (question, citations) in enumerate(zip(EXAMPLES, [["1.1"], ["1.2"], []]), 1):
        search = book.search(question)
        search["query_id"] = f"example-{n}"
        answer = grounded_answer(search, {"citations": citations, "complete": True})
        if answer["citations"] != citations:
            raise ValueError(f"示例未召回预期条款：{question}")
        items.append({"search": search, "answer": answer})
    return {"docs": {book.revision: book.source}, "examples": items}


if __name__ == "__main__":
    output = Path(__file__).resolve().parents[1] / "web/src/studio/rule-examples.json"
    output.write_text(json.dumps(examples(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
