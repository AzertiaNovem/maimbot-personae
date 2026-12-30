"""角色的时间：时区、一天从几点算起，以及“HH:MM”与真实时刻之间的换算。"""

from datetime import date, datetime, time, timedelta
from typing import Callable, Optional, Tuple
from zoneinfo import ZoneInfo

WEEKDAYS = "一二三四五六日"


def parse_clock(text: str) -> time:
    hour, _, minute = text.strip().replace("：", ":").partition(":")
    try:
        return time(int(hour) % 24, int(minute or 0))
    except ValueError as error:
        raise ValueError(f"时间要写成 HH:MM：{text}") from error


class LifeClock:
    def __init__(self, timezone: str, day_start: str, source: Optional[Callable[[], datetime]] = None) -> None:
        self.zone = ZoneInfo(timezone)
        self.day_start = parse_clock(day_start)
        self._source = source

    def now(self) -> datetime:
        return self._source().astimezone(self.zone) if self._source else datetime.now(self.zone)

    def day_of(self, moment: datetime) -> date:
        local = moment.astimezone(self.zone)
        return local.date() if local.time() >= self.day_start else local.date() - timedelta(days=1)

    def bounds(self, day: date) -> Tuple[datetime, datetime]:
        return (datetime.combine(day, self.day_start, self.zone),
                datetime.combine(day + timedelta(days=1), self.day_start, self.zone))

    def at(self, day: date, text: str) -> datetime:
        """某个生活日里的 HH:MM；早于一天起点的算作次日凌晨。"""
        clock = parse_clock(text)
        actual = day if clock >= self.day_start else day + timedelta(days=1)
        return datetime.combine(actual, clock, self.zone)

    def end_at(self, day: date, text: str) -> datetime:
        """区间终点：正好写成一天起点时，指的是这一天的结束。"""
        clock = parse_clock(text)
        return self.bounds(day)[1] if clock == self.day_start else self.at(day, text)

    def show(self, moment: datetime) -> str:
        return moment.astimezone(self.zone).strftime("%H:%M")


def day_label(day: date) -> str:
    return f"{day.year} 年 {day.month} 月 {day.day} 日，星期{WEEKDAYS[day.weekday()]}"


def time_of_day(moment: datetime) -> str:
    hour = moment.hour
    for limit, name in ((5, "凌晨"), (8, "清晨"), (11, "上午"), (13, "中午"), (17, "下午"), (19, "傍晚"), (23, "晚上")):
        if hour < limit:
            return name
    return "深夜"
