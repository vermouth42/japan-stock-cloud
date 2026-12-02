"""APIキー等のローカル設定読み込み(Ver.8.4、指示書5章)。

指示書「APIキーは環境変数またはGit管理対象外のローカル設定に保存する」に対応する。
環境変数が既に設定されていればそれを優先し、無ければgrowth_edge/.env
(`.gitignore`済み、コミットされない)があれば読み込む。python-dotenv等の
外部依存は増やさず、単純な KEY=VALUE 形式のみに対応する。
"""
from __future__ import annotations

import os
from pathlib import Path

_loaded = False


def load_local_env(path: str | Path | None = None) -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    env_path = Path(path) if path else Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)  # 既に設定済みの環境変数を上書きしない
