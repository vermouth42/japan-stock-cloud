"""前向き観測台帳・模擬通知の時刻記録(Ver.9.1エンジン再設計指示7章対応)。

戦略A2・C(A2_PREREGISTRATION.md・C_PREREGISTRATION.md)の事前登録仕様が要求する
「公式発表・受信・操作可能時刻の管理」「無反応銘柄・未発注も母集団に残す前向き
観測」を、後から書き換えられない追記専用(JSONL、1行=1イベント)の記録として
提供する。本モジュール自体はA2・Cのシグナル判定ロジックを一切含まない(事前登録の
判定条件はA2_PREREGISTRATION.md・C_PREREGISTRATION.mdに別途固定する)。

追記専用である理由: 後から特定の行を書き換え・削除できる形式では、「発表後に
選別して記録した」のか「前向きに全件記録した」のかを事後に区別できず、生存者
バイアスの排除を主張できない。本モジュールはappendのみを提供し、更新・削除の
APIを持たない。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class ObservationEvent:
    observed_at_utc: str  # このシステムが実際に記録した時刻(ISO8601、ログ生成時に確定)
    source: str  # 例: "tdnet", "meti_rss", "chusho_rss"
    code: str | None  # 対応表上の銘柄コード。テーマ全体のイベントで未特定ならNone
    theme_tag: str | None
    official_announcement_time: str | None  # 発表元が示す公式時刻(判明していればISO8601)
    received_time: str | None  # 本システムが実際に受信できた時刻(配信遅延含む)
    actionable_time: str | None  # 実際に発注操作が可能になった時刻
    outcome: str  # "signal_triggered" | "no_signal" | "not_ordered" | "pending"
    outcome_detail: str | None = None


def append_event(ledger_path: Path, event: ObservationEvent) -> None:
    """1件を追記する。既存行の書き換え・削除は提供しない(設計上の意図、上記docstring)。"""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(event), ensure_ascii=False) + "\n")


def read_all_events(ledger_path: Path) -> list[ObservationEvent]:
    if not ledger_path.exists():
        return []
    events = []
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        events.append(ObservationEvent(**json.loads(line)))
    return events
