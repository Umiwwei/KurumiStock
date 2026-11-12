"""向本地 .env 写入 Java 的 RSA 委托私钥，不回显、不覆盖已有密钥。"""

import argparse
import base64
import os
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("env_file", type=Path)
    path = parser.parse_args().env_file
    if path.is_symlink():
        raise SystemExit("请指定普通 .env 文件，不处理符号链接")
    text = path.read_text() if path.exists() else ""
    name = "AGENT_DELEGATION_PRIVATE_KEY_BASE64"
    if any(line.startswith(f"{name}=") and line.split("=", 1)[1].strip() for line in text.splitlines()):
        raise SystemExit("已有委托私钥，未覆盖")
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    encoded = base64.b64encode(key.private_bytes(serialization.Encoding.DER,
                                                serialization.PrivateFormat.PKCS8,
                                                serialization.NoEncryption())).decode()
    lines = [line for line in text.splitlines() if not line.startswith(f"{name}=")]
    lines.append(f"{name}={encoded}")
    # 原子替换，失败时保留原有 .env；密钥不会经过 stdout 或命令行参数。
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".agent-key-", delete=False) as output:
            temporary = Path(output.name)
            os.fchmod(output.fileno(), 0o600)
            output.write("\n".join(lines) + "\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print("已写入 Java 委托私钥；仅将该变量传给 Java 后端")


if __name__ == "__main__":
    main()
