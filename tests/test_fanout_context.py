"""fanout 的材料截断必须**说出来**。

踩过的坑：README 的前 900 字正好切在一个代码块中间，worker 看不到后半段，
于是断言「命令块未闭合，直接复制会报错」——文档其实是好的，错的是它不知道自己
拿到的是节选。留个标记，模型才会说「材料不全」而不是编一个 bug 出来。
"""

from __future__ import annotations

from pathlib import Path

from server.graph.fanout import _clip, workspace_context


def test_clip_keeps_short_text_untouched() -> None:
    assert _clip("很短", 100) == "很短"


def test_clip_announces_truncation() -> None:
    clipped = _clip("x" * 50, 10)

    assert clipped.startswith("x" * 10)
    assert "此处已截断" in clipped
    assert "全文共 50 字" in clipped


def test_workspace_context_marks_each_block(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# 标题\n" + "内容\n" * 500, encoding="utf-8")
    (tmp_path / "DESIGN.md").write_text("# 设计\n" + "细节\n" * 500, encoding="utf-8")

    context = workspace_context(str(tmp_path))

    # README 和 DESIGN 各被截断一次；文件树通常不会
    assert context.count("此处已截断") >= 2
    assert "《README 节选》" in context
    assert "《DESIGN 节选》" in context


def test_workspace_context_leaves_short_docs_clean(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("只有一行", encoding="utf-8")

    context = workspace_context(str(tmp_path))

    assert "只有一行" in context
    assert "此处已截断" not in context
