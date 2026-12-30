"""长期计划：旅行、探访、考试等跨天的安排。"""

from datetime import date, timedelta
from typing import List, Optional, Set

from ..models import Friend, LongPlan, PlanDraft
from ..store import Store

MAX_AHEAD_DAYS = 365
MAX_LENGTH_DAYS = 60
AFTERMATH_DAYS = 2
PREPARE_DAYS = 7
PLAN_FORMAT = ('{"title": "", "kind": "trip|visit|exam|project|celebration|other", "start_date": "YYYY-MM-DD", '
               '"end_date": "YYYY-MM-DD", "city": "离开本地时填目的地城市", "companions": ["朋友 id"], "detail": ""}')


class Plans:
    def __init__(self, store: Store) -> None:
        self._store = store

    def live(self, persona_id: str) -> List[LongPlan]:
        return [plan for plan in self._store.all(LongPlan, persona_id) if plan.status in ("confirmed", "ongoing")]

    def problems(self, persona_id: str, draft: PlanDraft, today: date, ignore: str = "") -> List[str]:
        """计划本身是否站得住。返回具体问题，空列表表示可以成立。"""
        found: List[str] = []
        if draft.kind not in ("trip", "visit", "exam", "project", "celebration", "other"):
            found.append(f"计划「{draft.title}」的 kind 不认识：{draft.kind}")
        if draft.end_date < draft.start_date:
            found.append(f"计划「{draft.title}」结束早于开始")
        if draft.end_date < today:
            found.append(f"计划「{draft.title}」已经过去了")
        if draft.start_date > today + timedelta(days=MAX_AHEAD_DAYS):
            found.append(f"计划「{draft.title}」太远，最多提前一年")
        if (draft.end_date - draft.start_date).days >= MAX_LENGTH_DAYS:
            found.append(f"计划「{draft.title}」太长，最多 {MAX_LENGTH_DAYS} 天")
        known: Set[str] = {friend.id for friend in self._store.all(Friend, persona_id)}
        unknown = [companion for companion in draft.companions if companion not in known]
        if unknown:
            found.append(f"计划「{draft.title}」里没有这些朋友 id：{'、'.join(unknown)}")
        away = draft.kind in ("trip", "visit")
        if away and not draft.city:
            found.append(f"出行计划「{draft.title}」要写目的地城市")
        for plan in self.live(persona_id):
            overlap = plan.start_date <= draft.end_date and draft.start_date <= plan.end_date
            if plan.id != ignore and away and plan.is_away() and overlap:
                found.append(f"与已有的「{plan.title}」（{plan.start_date} 至 {plan.end_date}）撞期")
        return found

    def add(self, persona_id: str, draft: PlanDraft, today: date, source: str) -> LongPlan:
        found = self.problems(persona_id, draft, today)
        if found:
            raise ValueError("；".join(found))
        plan = LongPlan(persona_id=persona_id, source=source, **draft.model_dump())
        plan.status = "ongoing" if plan.start_date <= today else "confirmed"
        return self._store.put(plan)

    def refresh(self, persona_id: str, today: date) -> None:
        for plan in self.live(persona_id):
            status = "done" if plan.end_date < today else "ongoing" if plan.start_date <= today else "confirmed"
            if status != plan.status:
                plan.status = status
                self._store.put(plan)

    def away_city(self, persona_id: str, day: date) -> str:
        """这一天若在外地，返回所在城市。"""
        trip = self.trip_on(persona_id, day)
        return trip.city if trip else ""

    def trip_on(self, persona_id: str, day: date) -> Optional[LongPlan]:
        """按日期判断，不看是否已经结束：次日清晨整理旅行最后一天的日记时，那天仍在外地。"""
        return next((plan for plan in self._store.all(LongPlan, persona_id)
                     if plan.status != "cancelled" and plan.is_away() and plan.start_date <= day <= plan.end_date), None)

    def describe(self, persona_id: str, day: date) -> List[str]:
        """与今天有关的计划，带上所处阶段。"""
        names = {friend.id: friend.name for friend in self._store.all(Friend, persona_id)}
        lines: List[str] = []
        for plan in self._store.all(LongPlan, persona_id):
            if plan.status == "cancelled":
                continue
            if plan.start_date <= day <= plan.end_date:
                number = (day - plan.start_date).days + 1
                stage = f"进行中，第 {number} 天，共 {(plan.end_date - plan.start_date).days + 1} 天"
            elif day < plan.start_date:
                left = (plan.start_date - day).days
                stage = f"还有 {left} 天" + ("，该准备了" if left <= PREPARE_DAYS else "")
            elif (day - plan.end_date).days <= AFTERMATH_DAYS:
                stage = "刚结束，还有余波"
            else:
                continue
            company = "、".join(names[friend] for friend in plan.companions if friend in names)
            where = f"，去{plan.city}" if plan.city else ""
            lines.append(f"{plan.title}（{plan.start_date} 至 {plan.end_date}{where}"
                         f"{f'，和{company}' if company else ''}；{stage}）{plan.detail}")
        return lines


def can_meet(friend: Friend, home_city: str, away_city: str) -> bool:
    """当面见到这位朋友在地理上是否成立。同行者由调用方另行放行。"""
    if away_city:
        return bool(friend.city) and friend.city == away_city
    return not friend.needs_travel or (bool(friend.city) and friend.city == home_city)
