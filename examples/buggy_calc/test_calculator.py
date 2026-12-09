"""calculator 的测试。当前应当有 3 个失败。"""

from calculator import add, average, is_even


def test_add():
    assert add(2, 3) == 5


def test_average():
    assert average([2, 4, 6]) == 4


def test_average_single():
    assert average([7]) == 7


def test_is_even():
    assert is_even(4) is True
    assert is_even(3) is False
