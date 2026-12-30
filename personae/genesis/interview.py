"""访谈：固定的开场问题 → 没有次数上限的追问 → 整理成角色档案。

追问一轮一轮进行，每轮都读过此前全部的回答。只有采访者觉得够了，或作者说够了，才会结束。
"""

from datetime import date
from typing import Callable, Dict, List

from pydantic import Field

from ..llm import Models
from ..models import Dossier, FollowUp, Loose
from ..prompts import HOUSE_RULES, JSON_ONLY

CORE_QUESTIONS: List[Dict[str, object]] = [
    {"id": "name", "title": "它叫什么名字？", "kind": "text", "required": True, "hint": "也可以写上昵称"},
    {"id": "birth_date", "title": "它的生日是哪一天？", "kind": "date", "required": True,
     "hint": "履历会从这一年开始，逐年写到今天"},
    {"id": "gender", "title": "它的性别，或你习惯用的称呼？", "kind": "text", "required": False, "hint": ""},
    {"id": "world", "title": "它生活在怎样的世界？", "kind": "area", "required": False,
     "hint": "留空就是现实当代。架空世界请写明与现实不同的地方"},
    {"id": "places", "title": "它在哪里长大，现在住在哪里？", "kind": "area", "required": True,
     "hint": "搬过家也写上，大概哪一年"},
    {"id": "family", "title": "家里有哪些人，关系怎么样？", "kind": "area", "required": False, "hint": ""},
    {"id": "occupation", "title": "它现在在读书，还是做什么工作？", "kind": "area", "required": True,
     "hint": "年级、专业、职位，平时忙不忙"},
    {"id": "temperament", "title": "它是个什么脾气的人？", "kind": "area", "required": True,
     "hint": "优点、毛病、口头禅、见不得的事"},
    {"id": "likes", "title": "它喜欢什么，讨厌什么？", "kind": "area", "required": False, "hint": ""},
    {"id": "appearance", "title": "它长什么样？", "kind": "area", "required": False, "hint": "生成照片时会用到"},
    {"id": "turning_points", "title": "有没有哪几年、哪几件事改变了它？", "kind": "area", "required": False,
     "hint": "你心里已有的情节都写在这里，没有就留空"},
    {"id": "friends", "title": "你希望它有怎样的朋友？", "kind": "area", "required": False,
     "hint": "网友还是身边人，有没有必须出现的人"},
    {"id": "friend_count", "title": "大约几位朋友？", "kind": "number", "required": False, "hint": "0 到 12，默认 5"},
    {"id": "tone", "title": "它的人生整体是什么味道？", "kind": "text", "required": False,
     "hint": "例如：平静里带点荒诞"},
    {"id": "taboos", "title": "有什么是绝对不能出现的？", "kind": "area", "required": False,
     "hint": "这些题材在履历和日后的每一天里都会避开"},
]


MAX_PER_ROUND = 3
FACT_BATCH = 12
_NOT_FACTS = ("friends", "friend_count", "tone", "taboos")

_SAME = str.maketrans("", "", " \t\r\n，。、；：？！“”‘’「」…,.;:?!\"'")


class NextRound(Loose):
    """采访者的下一步：要么再问几个，要么认为够了。"""

    enough: bool = False
    questions: List[str] = Field(default_factory=list, max_length=MAX_PER_ROUND)
    note: str = Field(default="", description="还想弄清什么；够了的话，说说为什么")


def missing_answers(answers: Dict[str, str]) -> List[str]:
    return [str(item["title"]) for item in CORE_QUESTIONS
            if item["required"] and not answers.get(str(item["id"]), "").strip()]


def validate_birth(answers: Dict[str, str], today: date) -> date:
    text = answers.get("birth_date", "").strip()
    try:
        born = date.fromisoformat(text)
    except ValueError as error:
        raise ValueError("生日请写成 2004-05-17 这样的格式") from error
    if born >= today:
        raise ValueError("生日要早于今天")
    return born


def transcript(answers: Dict[str, str], follow_ups: List[FollowUp], host_persona: str) -> str:
    lines = [f"问：{item['title']}\n答：{answers.get(str(item['id']), '').strip() or '（没有回答）'}"
             for item in CORE_QUESTIONS]
    lines += [f"追问：{item.question}\n答：{item.answer.strip() or '（跳过了）'}" for item in follow_ups]
    if host_persona:
        lines.append(f"聊天机器人现有的人设文字：\n{host_persona}")
    return "\n\n".join(lines)


async def ask_next(models: Models, answers: Dict[str, str], follow_ups: List[FollowUp], host_persona: str,
                   insist: bool) -> NextRound:
    """想下一轮问题。insist 表示采访者说过够了，但作者还想继续。"""
    closing = ("作者还想继续聊，所以这一轮 enough 必须为 false。换一个还没聊到的方面，或者挑一个提到过却没展开的细节往下问。"
               if insist else
               "全部说得清了，enough 填 true，questions 留空。不要为了多问而问，也不要因为已经问了很多就提前收尾：问题没有数量上限。")
    system = f"""你在采访一位作者，对方要为自己的角色写出从出生到今天的完整经历。采访一轮一轮进行，直到你觉得足够写了。

先对照下面几项，看目前的回答能不能说清楚：
- 从出生到今天的每个阶段：住在哪里、和谁一起、在读书还是在做什么；每次变动发生在哪一年、因为什么。
- 家里的每个人，以及它和他们真实的关系。
- 至少几件换个人就不成立的事：说不出口的、放不下的、别人都不理解的。
- 它想要什么，怕什么，在什么事情上会骗自己。
- 朋友是怎样的人，关系里有什么别扭的地方。
- 前后有没有互相矛盾的说法。
还有哪一项说不清，就接着问。{closing}

提问的方式：
- 一轮 1 到 {MAX_PER_ROUND} 个问题，围绕同一个话题。每个问题一句话，口语化，一次只问一件事。
- 像真的在听：先顺着上一轮的回答往下挖，答得具体有意思的地方追问细节；一个话题聊透了再换。
- 作者跳过的问题是不想答或没想好，不要换个说法再问，留着以后替他补。
- 不重复问过的内容，也不问作者早就说清楚的事。
- note：用一两句话对作者说。还要问时，说说你接下来还想弄清哪几方面；够了时，说说你已经了解了什么。
{JSON_ONLY}
格式：{{"enough": false, "questions": ["…"], "note": "…"}}"""
    asked = {item.question.translate(_SAME) for item in follow_ups}

    def check(result: NextRound) -> List[str]:
        if result.enough:
            return ["作者还想继续，enough 必须为 false，并给出新的问题"] if insist else []
        problems = [] if result.questions else ["还没有够，就要给出至少一个问题"]
        return problems + [f"这个问题已经问过了：{question}" for question in result.questions
                           if question.translate(_SAME) in asked]

    return await models.structured("builder", system, transcript(answers, follow_ups, host_persona), NextRound,
                                   check=check)


class Facts(Loose):
    facts: List[str] = Field(default_factory=list)


async def collect_facts(models: Models, answers: Dict[str, str], follow_ups: List[FollowUp],
                        report: Callable[[int, int], None]) -> List[str]:
    """逐批摘出作者说过的具体事实。访谈可以很长，一次写完会被模型的输出上限截断。"""
    said = [(str(item["title"]), answers.get(str(item["id"]), "").strip()) for item in CORE_QUESTIONS
            if item["id"] not in _NOT_FACTS]
    said += [(item.question, item.answer.strip()) for item in follow_ups]
    said = [(question, answer) for question, answer in said if answer]
    batches = [said[start:start + FACT_BATCH] for start in range(0, len(said), FACT_BATCH)]
    system = f"""下面是一段访谈的一部分，作者在介绍自己的角色。摘出作者说过的事实，日后写履历时会逐条落实。
- 一条一件具体的事，写成脱离上下文也看得懂的一句话，指明说的是谁。
- 保留年份、年龄、人名、地名、物件和原来的说法；作者给的是年龄，就按角色的生日换算出年份一并写上。
- 不概括，不合并，不遗漏，也不添加作者没说过的。没有具体事实就返回空数组。
{JSON_ONLY}
格式：{{"facts": ["…"]}}"""
    found: List[str] = []
    for index, batch in enumerate(batches):
        report(index, len(batches))
        user = (f"角色：{answers.get('name', '').strip()}，生日 {answers.get('birth_date', '').strip()}\n\n"
                + "\n\n".join(f"问：{question}\n答：{answer}" for question, answer in batch))
        result = await models.structured("builder", system, user, Facts)
        found += [fact for fact in result.facts if fact and fact not in found]
    return found


async def compose_dossier(models: Models, answers: Dict[str, str], follow_ups: List[FollowUp],
                          host_persona: str, today: date) -> Dossier:
    born = validate_birth(answers, today)
    system = f"""把下面这次访谈整理成角色档案。它会成为后续所有创作的事实依据。
- 作者说过的一律照办，不得改动；作者没说而又必需的，替他补上最自然的设定。
- 访谈回答与聊天机器人现有人设冲突时，以访谈回答为准。
- city 只写城市名。occupation 写清年级、专业或职位。
- nature 用一句话概括性情，不超过 30 字，不提任何具体经历或人名。
- appearance 写成可以直接拿去画图的外貌描述，不写衣服。
- friend_wishes 汇总作者对朋友的要求，必须出现的人要写全。
{HOUSE_RULES}
{JSON_ONLY}
字段（全部为字符串）：name, gender, world, hometown, city, occupation, family, nature, temperament, likes,
appearance, turning_points, taboos, tone, friend_wishes, extra"""

    def check(dossier: Dossier) -> List[str]:
        needed = {"name": "姓名", "city": "现居地", "occupation": "身份", "nature": "性情", "temperament": "脾气"}
        return [f"{field} 不能为空（{label}）" for field, label in needed.items() if not getattr(dossier, field)]

    dossier = await models.structured("builder", system, transcript(answers, follow_ups, host_persona), Dossier,
                                      check=check)
    count = answers.get("friend_count", "").strip()
    dossier.birth_date = born.isoformat()
    dossier.taboos = answers.get("taboos", "").strip()
    dossier.friend_count = max(0, min(12, int(count))) if count.isdigit() else 5
    return dossier
