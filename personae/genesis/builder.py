"""写履历：人生纲要 → 朋友 → 逐年记录。每写完一份就落库，中断后从缺的那份接着写。"""

from datetime import date
from typing import Callable, List, Optional, Tuple

from ..jobs import Progress
from ..llm import Models
from ..models import Dossier, Friend, FriendSketch, LifeOutline, Loose, Persona, YearRecord
from ..prompts import HOUSE_RULES, JSON_ONLY, bullet, dossier_facts, dossier_text
from ..store import Store

MAX_RECORDS = 60

Span = Tuple[int, int]


def year_spans(birth_year: int, current_year: int, limit: int = MAX_RECORDS) -> List[Span]:
    """默认一年一份；超过 limit 年的长寿角色，早年合并成段，最近 limit//2 年仍逐年。"""
    total = current_year - birth_year + 1
    if total <= limit:
        return [(year, year) for year in range(birth_year, current_year + 1)]
    recent = limit // 2
    early_end = current_year - recent
    early_years = early_end - birth_year + 1
    pieces = limit - recent
    spans: List[Span] = []
    for index in range(pieces):
        start = birth_year + early_years * index // pieces
        end = birth_year + early_years * (index + 1) // pieces - 1
        spans.append((start, end))
    return spans + [(year, year) for year in range(early_end + 1, current_year + 1)]


class Roster(Loose):
    friends: List[FriendSketch]


def _friend_text(friend: Friend) -> str:
    return (f"{friend.name}：{friend.met_year} 年认识，{friend.relation}，{friend.occupation}，{friend.personality}；"
            f"相识：{friend.how_met}；外貌：{friend.appearance}")


def _year_text(record: YearRecord) -> str:
    moments = bullet(
        f"{moment.when}：{moment.did}；{moment.underwent}（{moment.detail}）" for moment in record.moments)
    return f"【{record.label()}｜{record.age_label}｜{record.title}】{record.summary}\n{moments}"


class Builder:
    def __init__(self, store: Store, models: Models, today: Callable[[], date]) -> None:
        self._store = store
        self._models = models
        self._today = today

    def _dossier(self, persona_id: str) -> Dossier:
        persona = self._store.need(Persona, persona_id)
        if persona.dossier is None or not persona.dossier_approved:
            raise ValueError("请先确认角色档案")
        return persona.dossier

    def outline(self, persona_id: str) -> Optional[LifeOutline]:
        found = self._store.all(LifeOutline, persona_id)
        return found[0] if found else None

    async def build(self, persona_id: str, progress: Progress) -> None:
        dossier = self._dossier(persona_id)
        today = self._today()
        spans = year_spans(dossier.birth().year, today.year)
        total = 2 + dossier.friend_count + len(spans)

        outline = self.outline(persona_id)
        if outline is None:
            progress.report("构思人生纲要", 0, total)
            outline = await self._write_outline(dossier, today)
            outline.persona_id, outline.friends, outline.roster_ready = persona_id, [], dossier.friend_count == 0
            self._store.put(outline)
        if not outline.roster_ready:
            progress.report("想想它有哪些朋友", 1, total)
            outline.friends = await self._write_roster(dossier, outline, today)
            outline.roster_ready = True
            self._store.put(outline)

        for index, sketch in enumerate(outline.friends):
            if any(friend.name == sketch.name for friend in self._store.all(Friend, persona_id)):
                continue
            progress.report(f"认识朋友：{sketch.name}", 2 + index, total)
            await self.write_friend(persona_id, sketch)

        written = {(record.start_year, record.end_year) for record in self._store.all(YearRecord, persona_id)}
        for index, span in enumerate(spans):
            if span in written:
                continue
            label = str(span[0]) if span[0] == span[1] else f"{span[0]}–{span[1]}"
            progress.report(f"写下 {label} 年", 2 + dossier.friend_count + index, total)
            await self.write_year(persona_id, span)

        persona = self._store.need(Persona, persona_id)
        persona.status = "ready"
        self._store.put(persona)
        progress.report("履历写完了", total, total)

    async def _write_outline(self, dossier: Dossier, today: date) -> LifeOutline:
        birth_year = dossier.birth().year
        system = f"""为一个角色规划从 {birth_year} 年到 {today.year} 年的人生纲要，之后会据此逐年展开。
- chapters：3 到 10 个阶段，首尾相接、不重叠，从 {birth_year} 年起到 {today.year} 年止。每段写清主题、地点和要点。
- 作者写明的转折和说过的事实必须放在对应年份，没写年份的安排到最合理的时候。阶段之间要有因果，但不要让一切都服务于某个主题；留出走岔的路和不了了之的事。
- threads：2 到 5 条贯穿多年的线索，例如一件旧物、一段断了又续的关系、一个反复失败的尝试。
- 只定骨架，每个要点一句话。朋友名单和逐年的细节之后会另写，这里不用展开。
{HOUSE_RULES}
{JSON_ONLY}
格式：{{"chapters": [{{"start_year": 0, "end_year": 0, "theme": "", "place": "", "key_points": [""]}}],
"threads": [""]}}"""
        user = f"{dossier_text(dossier, today)}\n作者说过的事实：\n{dossier_facts(dossier)}"

        def check(outline: LifeOutline) -> List[str]:
            problems: List[str] = []
            chapters = outline.chapters
            if chapters[0].start_year != birth_year:
                problems.append(f"第一段要从 {birth_year} 年开始")
            if chapters[-1].end_year != today.year:
                problems.append(f"最后一段要到 {today.year} 年为止")
            for before, after in zip(chapters, chapters[1:], strict=False):
                if after.start_year not in (before.end_year, before.end_year + 1):
                    problems.append(f"{before.end_year} 与 {after.start_year} 之间的阶段没有衔接好")
            return problems

        return await self._models.structured("builder", system, user, LifeOutline, check=check)

    async def _write_roster(self, dossier: Dossier, outline: LifeOutline, today: date) -> List[FriendSketch]:
        """定下朋友名单。与人生阶段分开写：两件事挤在一次回答里，会思考的模型很容易超时。"""
        birth_year = dossier.birth().year
        system = f"""为一个角色定下 {dossier.friend_count} 位现在仍有往来的朋友，之后会逐一展开。
- 恰好 {dossier.friend_count} 位。先满足作者的要求，其余的人在年龄、性格、相识方式上彼此拉开差距，不要全是同学。
- met_year 要与人生阶段对得上，在 {birth_year} 到 {today.year} 之间。
- channel 填 online（主要在网上）、offline（主要当面）或 both。住在别的城市、见面要专程出行的，needs_travel 填 true。
- 至少考虑一位相处并不总是愉快的朋友。sketch 两三句话即可，不用展开。
{HOUSE_RULES}
{JSON_ONLY}
格式：{{"friends": [{{"name": "", "met_year": 0, "channel": "both", "city": "", "needs_travel": false, "sketch": "是谁、怎么认识、为什么留了下来"}}]}}"""
        user = f"""{dossier_text(dossier, today)}
作者说过的事实：
{dossier_facts(dossier)}
作者对朋友的要求：{dossier.friend_wishes or '没有特别要求'}

人生阶段：
{bullet(f"{c.start_year}–{c.end_year} {c.theme}（{c.place}）" for c in outline.chapters)}
贯穿多年的线索：
{bullet(outline.threads)}"""

        def check(roster: Roster) -> List[str]:
            problems = [] if len(roster.friends) == dossier.friend_count else [f"friends 要恰好 {dossier.friend_count} 位"]
            names = [friend.name for friend in roster.friends]
            if len(set(names)) != len(names):
                problems.append("朋友不能重名")
            for friend in roster.friends:
                if not birth_year <= friend.met_year <= today.year:
                    problems.append(f"{friend.name} 的相识年份不在角色的人生范围内")
                if friend.needs_travel and friend.city == dossier.city:
                    problems.append(f"{friend.name} 与角色同城，needs_travel 应为 false")
            return problems

        return (await self._models.structured("builder", system, user, Roster, check=check)).friends

    async def write_friend(self, persona_id: str, sketch: FriendSketch, replace: Optional[Friend] = None) -> Friend:
        dossier = self._dossier(persona_id)
        today = self._today()
        outline = self.outline(persona_id)
        others = [friend for friend in self._store.all(Friend, persona_id) if replace is None or friend.id != replace.id]
        system = f"""把一位朋友写成活生生的人。读者是角色自己，它要凭这份资料回忆起这个人。
- how_met：相识的完整经过，300 字左右。写清年份月份、地点、第一句话、当时的误会或尴尬，以及从认识到熟起来的那一步。
- getting_along：相处模式，150 字左右。谁先找谁、聊什么、怎么吵架、怎么和好、有什么不成文的规矩。
- relation：一句话定位，例如“吵不散的旧同桌”。closeness：0 到 100。
- speech：说话习惯，能让人只看一句话就认出是谁。
- appearance：可以直接拿去画图的外貌，不写衣服。
- shared_memories：3 到 6 件共同经历，每件一两句，带年份。
{HOUSE_RULES}
{JSON_ONLY}
字段：gender, age_note, occupation, personality, how_met, getting_along, relation, closeness（整数）, appearance, speech, shared_memories"""
        user = f"""角色：
{dossier_text(dossier, today)}
作者说过的事实（与这位朋友有关的必须写进来）：
{dossier_facts(dossier)}

人生纲要：
{bullet(f"{c.start_year}–{c.end_year} {c.theme}（{c.place}）" for c in (outline.chapters if outline else []))}

已经写好的朋友（不要雷同，可以互相认识）：
{bullet(_friend_text(friend) for friend in others)}

现在要写的人：{sketch.name}，{sketch.met_year} 年相识，{sketch.channel}，住在{sketch.city or '未定'}，见面{'需要' if sketch.needs_travel else '不需要'}远行。
梗概：{sketch.sketch}"""

        class Portrait(Friend):
            name: str = sketch.name
            met_year: int = sketch.met_year

        def check(friend: Friend) -> List[str]:
            problems = []
            if len(friend.how_met) < 80:
                problems.append("how_met 太短，要写出相识的完整经过")
            if len(friend.getting_along) < 40:
                problems.append("getting_along 太短")
            if len(friend.shared_memories) < 2:
                problems.append("shared_memories 至少两件")
            return problems

        portrait = await self._models.structured("builder", system, user, Portrait, check=check)
        body = portrait.model_dump()
        body.update(id=replace.id if replace else "", persona_id=persona_id, name=sketch.name, met_year=sketch.met_year,
                    channel=sketch.channel, city=sketch.city, needs_travel=sketch.needs_travel,
                    recent=replace.recent if replace else [], last_contact=replace.last_contact if replace else None)
        return self._store.put(Friend.model_validate(body))

    async def write_year(self, persona_id: str, span: Span, replace: Optional[YearRecord] = None,
                         wish: str = "") -> YearRecord:
        dossier = self._dossier(persona_id)
        today = self._today()
        outline = self.outline(persona_id)
        if outline is None:
            raise ValueError("还没有人生纲要")
        friends = self._store.all(Friend, persona_id)
        records = [record for record in self._store.all(YearRecord, persona_id) if replace is None or record.id != replace.id]
        before = [record for record in records if record.end_year < span[0]][-2:]
        after = [record for record in records if record.start_year > span[1]][:1]
        known = [friend for friend in friends if friend.met_year <= span[1]]
        chapter = next((c for c in outline.chapters if c.start_year <= span[0] <= c.end_year), outline.chapters[-1])
        born = dossier.birth().year
        ages = f"{max(0, span[0] - born)} 岁" if span[0] == span[1] else f"{span[0] - born}–{span[1] - born} 岁"
        single = span[0] == span[1]
        early = "这时它还太小，记忆来自家人的转述，请写成“听说”的口吻。" if span[1] - born <= 3 else ""
        current = (f"今年还没过完，只写到 {today.month} 月 {today.day} 日为止，之后的事一个字都不要写。"
                   if span[1] == today.year else "")
        system = f"""写下角色{'这一年' if single else '这一段年月'}的经历，作为它日后回忆的依据。读者是角色自己。
- summary：200 字左右的概述，讲清楚这{'一年' if single else '段日子'}是怎么过来的。
- moments：{'4 到 7' if single else '6 到 10'} 件具体的事，按时间先后。when 写月份或季节{'' if single else '并带上年份'}；did 是它做了什么；
  underwent 是落到它头上的事；people 是在场的人；feeling 是当时的感受；detail 是一个多年后仍记得的细节。
- 大事不必每年都有。多数年份由小事撑起来，小事也要有头有尾。
- open_threads：到年底还没有着落的事，0 到 3 条。上一年留下的线索，这一年可以推进、可以搁置，也可以突然了结。
- 作者说过的事实里，属于{'这一年' if single else '这一段'}的必须写进来，细节照原样；不属于的不要提前或重复写。
- 认识新朋友的那一年，要写到相识的经过，与朋友资料一致；还没认识的朋友不得出现。
{early}{current}
{HOUSE_RULES}
{JSON_ONLY}
格式：{{"title": "这一年的名字", "place": "", "summary": "", "moments": [{{"when": "", "did": "", "underwent": "", "people": [""], "feeling": "", "detail": ""}}], "open_threads": [""]}}"""
        met_now = [friend.name for friend in friends if span[0] <= friend.met_year <= span[1]]
        user = f"""角色：
{dossier_text(dossier, today)}
作者说过的事实：
{dossier_facts(dossier)}

所处阶段：{chapter.start_year}–{chapter.end_year} {chapter.theme}（{chapter.place}）
{bullet(chapter.key_points)}
贯穿多年的线索：
{bullet(outline.threads)}

此时已认识的朋友：
{bullet(_friend_text(friend) for friend in known)}
这段时间里新认识的：{'、'.join(met_now) or '没有'}

前两份记录：
{chr(10).join(_year_text(record) for record in before) or '（这是最早的一份）'}
{'紧接着的一份（不要与它矛盾）：' + chr(10) + _year_text(after[0]) if after else ''}

现在写：{span[0] if single else f'{span[0]}–{span[1]}'} 年，{ages}。{'作者的要求：' + wish if wish else ''}"""
        strangers = {friend.name for friend in friends if friend.met_year > span[1]}

        class Year(YearRecord):
            start_year: int = span[0]
            end_year: int = span[1]

        def check(record: YearRecord) -> List[str]:
            problems = []
            if len(record.moments) < 3:
                problems.append("moments 至少三件")
            early_birds = strangers & {name for moment in record.moments for name in moment.people}
            if early_birds:
                problems.append(f"这时还没认识：{'、'.join(sorted(early_birds))}")
            return problems

        draft = await self._models.structured("builder", system, user, Year, check=check)
        body = draft.model_dump()
        body.update(id=replace.id if replace else "", persona_id=persona_id, start_year=span[0], end_year=span[1],
                    age_label=ages, source="interview")
        return self._store.put(YearRecord.model_validate(body))
