"""Sensitive workspace paths and plain-text configuration in event records."""

import re
from pathlib import Path

_PRIVATE_NAMES = {
    ".env", ".git", ".ssh", ".aws", ".gnupg", ".kube", ".netrc", ".npmrc", ".pypirc",
    "id_rsa", "id_ed25519", "id_ecdsa", "key.txt", "credentials.json", "credentials.ini",
    "secrets.json", "secrets.yaml", "secrets.yml", "secrets.toml",
}


def sensitive(path: Path) -> bool:
    """文件选择、预览、文件工具和旧日志共用的工作区相对路径规则。"""
    for part in path.parts:
        name = part.casefold().rstrip(" .")
        if (name in _PRIVATE_NAMES or (name.startswith(".env.") and name != ".env.example")
                or name.endswith((".pem", ".key", ".p12", ".pfx", ".jks"))):
            return True
    return False


_SEARCH_LINE = re.compile(r"^([^:\r\n]{1,1024}):\d+:[^\r\n]*", re.MULTILINE)
_CONFIG = re.compile(
    r"""(\b(?:[\w.-]{1,100}_)?(?:password|passwd|secret|token|api_key|access_key|private_key)["']?[ \t]*[:=][ \t]*)"""
    r"""(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)""", re.IGNORECASE,
)


def mask_config(text: str) -> str:
    # 旧日志中的搜索结果也走这条路径，不能只依赖新版搜索工具的过滤。
    if ":" in text:
        text = _SEARCH_LINE.sub(lambda m: "***" if sensitive(Path(m[1])) else m[0], text)
    return _CONFIG.sub(r"\g<1>***", text)
