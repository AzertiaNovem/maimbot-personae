"""访谈：固定的核心问题 → 针对空白的追问 → 整理成角色档案。"""

from datetime import date
from typing import Dict, List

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


class FollowUps(Loose):
    questions: List[str] = Field(min_length=3, max_length=6)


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
    lines += [f"追问：{item.question}\n答：{item.answer.strip() or '（没有回答）'}" for item in follow_ups]
    if host_persona:
        lines.append(f"聊天机器人现有的人设文字：\n{host_persona}")
    return "\n\n".join(lines)


async def ask_follow_ups(models: Models, answers: Dict[str, str], host_persona: str) -> List[FollowUp]:
    system = f"""你在采访一位作者，对方要为自己的角色写出从出生到今天的完整经历。
读完已有的回答，提出 3 到 6 个追问。追问的目标是：
- 填上会让逐年履历写不下去的空白（搬家、转学、休学、换工作、家人变动的时间）；
- 解开互相矛盾的地方；
- 问出只有这个角色才会有的东西，例如一件说不出口的事、一个坚持多年的怪习惯。
不要重复已经回答过的内容，不要问可以由你自己合理编出的琐事。每个问题一句话，口语化。
{JSON_ONLY}
格式：{{"questions": ["…", "…", "…"]}}"""
    result = await models.structured("builder", system, transcript(answers, [], host_persona), FollowUps)
    return [FollowUp(question=question) for question in result.questions]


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
