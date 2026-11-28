"""时刻取证基础类型：区分「明确发生时刻」与「仅有日期精度」的历史记录。

核心原则（对应业务约定）：

- 存量室内试验只有 ``YYYY-MM-DD`` 这类日期串，没有时分和时区，迁移后只能保留
  日期精度（``OccurrencePrecision.DATE``），绝不虚构一次明确发生时刻。
- 补报数据带 ISO-8601 偏移量（如 ``2026-09-15T14:30:00+08:00``），属于明确
  发生时刻（``OccurrencePrecision.INSTANT``），统一换算为 UTC 时刻存储与比较，
  同时保留原始字符串，跨时区重复导入不会二次偏移。
- 日期之间的覆盖判断按本地日历日进行；时刻之间的覆盖判断按 UTC 绝对时间进行。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from enum import Enum
from zoneinfo import ZoneInfo


class OccurrencePrecision(str, Enum):
    """发生时刻的记录精度。"""

    DATE = "date"        # 只有日期，时分/时区未知
    INSTANT = "instant"  # 带时区偏移的明确发生时刻


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Occurrence:
    """一次业务事件的发生时刻。

    ``date_only`` 为真时只承诺日历日精度：``day`` 有值、``instant_utc`` 为 None；
    为假时 ``instant_utc`` 是带 tzinfo 的 UTC ``datetime``，``day`` 取该时刻在
    原始时区（或显式给出的展示时区）下的本地日历日。
    """

    precision: OccurrencePrecision
    day: date
    instant_utc: datetime | None = None
    source_offset: str | None = None
    raw: str = ""

    @property
    def is_instant(self) -> bool:
        return self.precision == OccurrencePrecision.INSTANT

    def to_payload(self) -> dict[str, object]:
        return {
            "precision": self.precision.value,
            "day": self.day.isoformat(),
            "instant_utc": self.instant_utc.isoformat() if self.instant_utc else None,
            "source_offset": self.source_offset,
            "raw": self.raw,
        }


def parse_occurrence(value: str) -> Occurrence:
    """把外部传入的日期/时刻串解析为 :class:`Occurrence`。

    接受：

    - ``YYYY-MM-DD``：日期精度，不补任何时分；
    - ISO-8601 时刻串（``2026-09-15T14:30+08:00``、``...Z``、带毫秒等）：
      明确时刻，统一换算到 UTC；
    - 裸 ``YYYY-MM-DDTHH:MM[:SS]``（无任何时区信息）：仍属日期精度，
      记录其原始写法但不构造 UTC 时刻，避免虚构时区。
    """
    text = (value or "").strip()
    if not text:
        raise ValueError("发生时刻不能为空")

    if _DATE_RE.match(text):
        return Occurrence(
            precision=OccurrencePrecision.DATE,
            day=date.fromisoformat(text),
            raw=text,
        )

    normalized = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"无法解析的发生时刻：{value}") from exc

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        # 有时分但没有时区：不能虚构时区，按日期精度保留原始日历日。
        return Occurrence(
            precision=OccurrencePrecision.DATE,
            day=parsed.date(),
            raw=text,
        )

    offset = parsed.utcoffset()
    instant_utc = parsed.astimezone(timezone.utc)
    return Occurrence(
        precision=OccurrencePrecision.INSTANT,
        day=parsed.date(),
        instant_utc=instant_utc,
        source_offset=_format_offset(offset),
        raw=text,
    )


def _format_offset(offset) -> str:
    total = int(offset.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    hours, remainder = divmod(total, 3600)
    minutes = remainder // 60
    return f"{sign}{hours:02d}:{minutes:02d}"


def parse_instant_window(start: str, end: str, display_tz: str = "Asia/Shanghai") -> tuple[datetime, datetime]:
    """把标定凭据的生效起止串解析为 UTC 闭区间端点。

    端点允许：

    - 带偏移的 ISO 时刻（按绝对时间换算）；
    - ``YYYY-MM-DD`` 或 ``YYYY-MM-DD HH:MM``（视为 ``display_tz`` 本地时间，
      标定登记的 09:00/17:00 都是试验室本地墙钟时间）。
    """
    tz = ZoneInfo(display_tz)
    start_dt = _parse_window_endpoint(start, tz, is_end=False)
    end_dt = _parse_window_endpoint(end, tz, is_end=True)
    if end_dt <= start_dt:
        raise ValueError("生效区间的结束时刻必须晚于开始时刻")
    return start_dt.astimezone(timezone.utc), end_dt.astimezone(timezone.utc)


def _parse_window_endpoint(value: str, tz: ZoneInfo, *, is_end: bool) -> datetime:
    text = (value or "").strip()
    if not text:
        raise ValueError("生效区间端点不能为空")
    if _DATE_RE.match(text):
        local_day = date.fromisoformat(text)
        wall_time = time.max.replace(microsecond=0) if is_end else time.min
        return datetime.combine(local_day, wall_time, tzinfo=tz)
    normalized = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"无法解析的区间端点：{value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed


def instant_covers(window_start_utc: datetime, window_end_utc: datetime, instant_utc: datetime) -> bool:
    """闭区间判断：明确时刻落在 [开始, 结束] 内（含 09:00 与 17:00 两个边界）。"""
    return window_start_utc <= instant_utc <= window_end_utc


def date_covers(window_start_utc: datetime, window_end_utc: datetime, day: date, display_tz: str) -> bool:
    """日期精度的宽松覆盖判断：凭据生效区间在该本地日历日内有任意交集。

    仅用于「旧日期查询」这类只能按天核对的场景；不能据此出具正式准用结论。
    """
    tz = ZoneInfo(display_tz)
    day_start = datetime.combine(day, time.min, tzinfo=tz).astimezone(timezone.utc)
    day_end = datetime.combine(day, time.max.replace(microsecond=0), tzinfo=tz).astimezone(timezone.utc)
    return window_start_utc <= day_end and window_end_utc >= day_start
