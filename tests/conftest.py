"""pytest 的临时目录兜底。

``pyproject.toml`` 里把 basetemp 指到了 ``.tmp/pytest``——因为 Windows 沙箱里
系统临时目录不可写（见 sitecustomize.py 的说明），不这么设的话 pytest 会把
``pytest-of-*/`` 漏进仓库根。

代价是：干净克隆里根本没有 ``.tmp/``（它被 gitignore），pytest 一建临时目录就
``FileNotFoundError`` —— CI 上就是这么挂的，本地因为目录早就存在反而看不出来。

这里在配置阶段把 basetemp 的父目录建出来，两边都成立。
"""

from __future__ import annotations

from pathlib import Path


def pytest_configure(config) -> None:
    base = config.getoption("basetemp", None)
    if not base:
        return
    # parent 而不是本身：pytest 自己会删掉并重建 basetemp，我们只需要它在的那个目录
    Path(str(base)).parent.mkdir(parents=True, exist_ok=True)
