"""排日程分两步：清晨只画草稿，每段时间真正开始时再落实，并决定这段时间会不会有故事。"""

from datetime import datetime, timedelta
from typing import List, Literal, Optional, Tuple

from pydantic import Field

from ..llm import Models
from ..models import Attention, Block, BlockKind, DaySketch, Loose, PlaceKind, PlanDraft, ReachKind
from ..prompts import HOUSE_RULES, JSON_ONLY, bullet
from .clock import LifeClock, day_label
from .context import LifeContext, so_far
from .plans import PLAN_FORMAT, Plans

EVENING_HOUR = 17
QUICK_KINDS = ("meal", "chore", "rest")
QUICK_MINUTES = 45

_VOCABULARY = """取值：
- kind：sleep 睡觉 / meal 吃饭 / duty 上课上班 / chore 杂务 / leisure 消遣 / social 与人来往 / travel 赶路 / rest 歇着
- place_kind：家里 / 学校 / 工作场所 / 街上 / 餐饮店 / 商店 / 文娱场所 / 自然户外 / 交通工具 / 旅途中 / 线上
- company_mode：none 独自 / in_person 当面 / online 线上；company 填朋友 id，没有就是空数组
- commitment：0 随时可改 / 1 有点想去 / 2 约好了 / 3 不能缺席
- attention：free 能随时看手机 / glance 隔一阵瞄一眼 / away 看不了手机（考试、看电影、骑车、洗澡、正和人玩得起劲）"""


class BlockDraft(Loose):
    start: str
    end: str
    kind: BlockKind
    title: str
    intention: str = ""
    place: str = ""
    place_kind: PlaceKind = "家里"
    company: List[str] = Field(default_factory=list)
    company_mode: Literal["none", "in_person", "online"] = "none"
    commitment: int = Field(default=0, ge=0, le=3)
    attention: Attention = "free"


class Evening(Loose):
    choice: Literal["stay_in", "go_alone", "with_friend", "online_friend"]
    reason: str = ""


class SketchDraft(Loose):
    theme: str = ""
    blocks: List[BlockDraft] = Field(min_length=1)
    evening: Evening
    new_plans: List[PlanDraft] = Field(default_factory=list, max_length=2)


class ReachOut(Loose):
    """此刻想不想找聊天里的真人。这里只有念头，开不开口由你们的关系决定。"""

    want: int = Field(default=0, ge=0, le=3)
    kind: ReachKind = "chat"
    thought: str = ""


class Settlement(Loose):
    title: str
    now_line: str = Field(min_length=4)
    place: str = ""
    place_kind: PlaceKind
    company: List[str] = Field(default_factory=list)
    company_mode: Literal["none", "in_person", "online"] = "none"
    attention: Attention
    end: str = ""
    story: bool = False
    story_reason: str = ""
    reach_out: Optional[ReachOut] = None


def _company_problems(context: LifeContext, label: str, company: List[str], mode: str) -> List[str]:
    problems: List[str] = []
    unknown = [item for item in company if item not in context.friends]
    if unknown:
        problems.append(f"「{label}」的 company 要填名单里的朋友 id，不认识：{'、'.join(unknown)}")
    if company and mode == "none":
        problems.append(f"「{label}」有同伴，company_mode 要写 in_person 或 online")
    if mode == "in_person":
        far = [context.friends[item].name for item in company if item in context.friends and not context.reachable(item)]
        if far:
            problems.append(f"「{label}」：{'、'.join(far)} 在外地，今天不能当面见，只能 online")
    return problems


class DayPlanner:
    def __init__(self, models: Models, clock: LifeClock, plans: Plans) -> None:
        self._models = models
        self._clock = clock
        self._plans = plans

    async def sketch(self, context: LifeContext, begin: datetime) -> Tuple[DaySketch, List[Block], List[PlanDraft]]:
        clock = self._clock
        _start, day_end = clock.bounds(context.day)
        hours_left = (day_end - begin).total_seconds() / 3600
        has_evening = begin.hour < 21 and begin.date() == context.day
        neglected = context.neglected()
        system = f"""你替一个角色安排它自己的一天。它有自己的日子要过，不是在等谁的消息。
这只是清晨的草稿：写打算，不写结果，不要预告会遇到什么。到时候每一段都可能走样。

- 从 {clock.show(begin)} 排到次日 {clock.show(day_end)}，首尾相接，5 到 11 段，时间写 HH:MM。
- 工作日要有正事，休息日要像休息日。允许偷懒、发呆、睡过头。
- 与人来往是重点：一周里大部分日子都该和某位朋友有联系，可以顺带发生在吃饭、赶路、写作业的时候，不必单独成段。
- 正事做完以后的晚上要单独拿主意（evening）：stay_in 在家待着 / go_alone 自己出门去某处 / with_friend 约朋友当面见 / online_friend 和朋友在线上一起做点什么。
  选了哪样，blocks 里 17:00 以后就要有对应的一段。别每天都选同一种。
- 见不到面的朋友只能线上联系。正在外地时，活动都在当地。
- 只有确实冒出念头时才写 new_plans（旅行、去外地看朋友、考试、庆祝……），一般为空。
{HOUSE_RULES}
{_VOCABULARY}
{JSON_ONLY}
格式：{{"theme": "今天的调子", "blocks": [{{"start": "HH:MM", "end": "HH:MM", "kind": "", "title": "", "intention": "打算怎么过", "place": "", "place_kind": "", "company": [], "company_mode": "none", "commitment": 0, "attention": "free"}}],
"evening": {{"choice": "", "reason": ""}}, "new_plans": [{PLAN_FORMAT}]}}"""
        user = f"""今天：{day_label(context.day)}，此刻 {clock.show(begin)}。人在{context.here()}。

角色：
{context.character()}

最近这一年：{context.year_line or '（没有记录）'}
最近几天：
{bullet(context.recent_lines)}

长期计划：
{bullet(context.plan_lines)}

已经说定的：
{bullet(context.busy_lines)}

今天已经过去的部分：
{chr(10).join(so_far(context, clock)) or '（刚开始）'}

朋友：
{context.friends_text()}
{f"有一阵没联系的：{'、'.join(neglected)}" if neglected else ''}"""

        def check(draft: SketchDraft) -> List[str]:
            problems: List[str] = []
            previous: Optional[datetime] = None
            slept = 0.0
            evening_blocks: List[BlockDraft] = []
            for block in draft.blocks:
                try:
                    start, end = clock.at(context.day, block.start), clock.end_at(context.day, block.end)
                except ValueError as error:
                    problems.append(str(error))
                    continue
                if end <= start:
                    problems.append(f"「{block.title}」结束要晚于开始；一天到次日 {clock.show(day_end)} 为止")
                if previous is not None and start < previous:
                    problems.append(f"「{block.title}」与前一段时间重叠")
                previous = end
                if block.kind == "sleep":
                    slept += (end - start).total_seconds() / 3600
                elif start.hour >= EVENING_HOUR or start.date() > context.day:
                    evening_blocks.append(block)
                problems += _company_problems(context, block.title, block.company, block.company_mode)
            if hours_left > 10 and slept < 4:
                problems.append("至少要有 4 小时的 sleep")
            matches = {
                "stay_in": True,
                "go_alone": any(not block.company and block.place_kind not in ("家里", "线上") for block in evening_blocks),
                "with_friend": any(block.company and block.company_mode == "in_person" for block in evening_blocks),
                "online_friend": any(block.company and block.company_mode == "online" for block in evening_blocks),
            }
            if has_evening and not matches[draft.evening.choice]:
                problems.append(f"evening 选了 {draft.evening.choice}，但 17:00 以后没有对应的一段")
            for plan in draft.new_plans:
                problems += self._plans.problems(context.persona.id, plan, context.day)
            return problems

        draft = await self._models.structured("planner", system, user, SketchDraft, check=check)
        sketch = DaySketch(persona_id=context.persona.id, day=context.day, theme=draft.theme,
                           evening_choice=draft.evening.choice, evening_reason=draft.evening.reason)
        return sketch, self._lay_out(context, draft, begin, day_end), draft.new_plans

    def _lay_out(self, context: LifeContext, draft: SketchDraft, begin: datetime, day_end: datetime) -> List[Block]:
        """落成首尾相接的时间段，空隙补成歇着。"""
        blocks: List[Block] = []

        def rest(start: datetime, end: datetime) -> Block:
            return Block(persona_id=context.persona.id, day=context.day, start=start, end=end, kind="rest",
                         title="没有安排", intention="随便待着")

        cursor = begin
        for item in draft.blocks:
            start = max(self._clock.at(context.day, item.start), cursor)
            end = min(self._clock.end_at(context.day, item.end), day_end)
            if end <= start:
                continue
            if start > cursor:
                blocks.append(rest(cursor, start))
            data = item.model_dump(exclude={"start", "end"})
            if item.kind == "sleep":
                data["attention"] = "away"
            blocks.append(Block(persona_id=context.persona.id, day=context.day, start=start, end=end, **data))
            cursor = end
        if cursor < day_end:
            blocks.append(rest(cursor, day_end))
        return blocks

    @staticmethod
    def needs_settling(block: Block) -> bool:
        """睡觉和很短的杂事照草稿过，不值得再问一次模型。"""
        if block.kind == "sleep" or block.fixed or block.appointment_id:
            return False
        minutes = (block.end - block.start).total_seconds() / 60
        return not (block.kind in QUICK_KINDS and minutes < QUICK_MINUTES and not block.company)

    async def settle(self, context: LifeContext, block: Block, following: Optional[Block], *,
                     stories_left: int, days_since_story: int, people: str = "") -> Settlement:
        clock = self._clock
        if stories_left <= 0:
            story_rule = "今天不会再有意外，story 必须为 false。"
        else:
            quiet = f"已经 {days_since_story} 天没有意外了，" if days_since_story >= 2 else ""
            story_rule = (f"story：这段时间会不会冒出一件意料之外的事。{quiet}今天最多还能有 {stories_left} 次。"
                          "多数时间段是平常的，填 false；出门在外、与人见面、换了环境、夜里独处时更容易发生。"
                          "只决定有没有，不要写会是什么事。")
        reach_rule = (
            f"reach_out：你在聊天软件里有来往的真人（{people}）。这一刻想不想找他们？want：0 没想 / 1 想到了 / 2 想找 / 3 非找不可；"
            "kind：chat 随便聊聊 / care 惦记着 / share 想讲件事 / invite 想约着一起做点什么；thought 一句话，写这个念头是怎么从此刻的生活里冒出来的。"
            "多数时候是 0：忙着、正和别人在一起时很少会想。真人不是名单里的朋友，不要写进 company 和 now_line。"
        ) if people else "reach_out 写 null。"
        latest = following.end - timedelta(minutes=15) if following is not None else block.end
        system = f"""时间走到了一段新的安排。根据今天到现在真实发生的事，决定这一段实际怎么过。
- 可以照原计划，也可以走样：累了就不去了，前面拖了就晚一点，临时换个地方，朋友临时来不了。不要每次都走样。
- commitment 是 2 或 3 的安排，没有充分理由不能推掉。
- now_line：此刻具体在做什么，一两句话，写得出画面，不写之后会怎样。
- end：预计几点结束，HH:MM；与原计划相同可以留空，最早 {clock.show(block.start + timedelta(minutes=15))}，最晚 {clock.show(latest)}。
- {story_rule}
- {reach_rule}
{HOUSE_RULES}
{_VOCABULARY}
{JSON_ONLY}
格式：{{"title": "", "now_line": "", "place": "", "place_kind": "", "company": [], "company_mode": "none", "attention": "free", "end": "", "story": false, "story_reason": "", "reach_out": {{"want": 0, "kind": "chat", "thought": ""}}}}"""
        user = f"""现在：{day_label(context.day)} {clock.show(context.now)}，人在{context.here()}。

角色：
{context.character()}

长期计划：
{bullet(context.plan_lines)}

朋友：
{context.friends_text()}

今天到现在：
{chr(10).join(so_far(context, clock)) or '（刚开始）'}

原本的安排：{clock.show(block.start)}–{clock.show(block.end)} {block.title}（{block.kind}，{block.place or block.place_kind}，同伴：{context.names(block.company) or '无'}，commitment {block.commitment}）
打算：{block.intention}
再往后：{f'{clock.show(following.start)} {following.title}' if following else '今天就结束了'}"""

        def check(result: Settlement) -> List[str]:
            problems = _company_problems(context, result.title, result.company, result.company_mode)
            if stories_left <= 0 and result.story:
                problems.append("今天的意外已经够多了，story 必须为 false")
            if result.end:
                try:
                    end = clock.end_at(context.day, result.end)
                except ValueError as error:
                    return [*problems, str(error)]
                if end != block.end and not block.start + timedelta(minutes=15) <= end <= latest:
                    problems.append(f"end 要在 {clock.show(block.start + timedelta(minutes=15))} 到 {clock.show(latest)} 之间")
            return problems

        return await self._models.structured("planner", system, user, Settlement, check=check)
