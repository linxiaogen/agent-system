"""Windows 环境修补（自动加载，无需手工 import）。

问题：Python 3.14 在 Windows 上会按 ``mode`` 参数设置目录权限。
``tempfile.mkdtemp()`` 默认用 ``0o700`` 建目录，结果生成一个只有所有者可访问的
DACL；在受限令牌（本机的沙箱环境）下，连当前进程自己都会失去写权限，于是
``pip`` / ``venv`` / ``pytest tmp_path`` 全部报 PermissionError。

做法：Windows 上把 ``os.mkdir`` 的 mode 参数丢掉，恢复 3.13 及以前的语义
（Windows 本来就靠 ACL 而不是 POSIX mode 控制权限）。目录权限由父目录继承。

只在 Windows 生效；其他平台完全不动。
"""

import os as _os

if _os.name == "nt":
    _real_mkdir = _os.mkdir

    def _mkdir(path, mode=0o777, *, dir_fd=None):  # noqa: ARG001 - mode 故意忽略
        if dir_fd is None:
            return _real_mkdir(path)
        return _real_mkdir(path, dir_fd=dir_fd)

    _os.mkdir = _mkdir
