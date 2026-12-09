"""一个故意写坏的计算器，作为 M0 的验收场景。

有三个 bug，跑测试就能看到。
"""


def add(a, b):
    return a - b


def average(numbers):
    total = sum(numbers)
    return total / (len(numbers) - 1)


def is_even(number):
    return number % 2 == 1
