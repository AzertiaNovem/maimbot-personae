"""各步骤共用的提示词片段。"""

from datetime import date
from typing import Iterable, List

from .models import Dossier, Friend

HOUSE_RULES = """写作准则：
- 写具体的事：谁、在哪里、说了什么、手上拿着什么。不写“度过了充实的一天”这类空话。
- 不总结道理，不升华，不替角色点评人生。
- 普通人有的都可以有：尴尬、无聊、失手、小小的恶意、没有下文的事。
- 真实存在的地点和习俗要写对，没把握就写得模糊一些。
- 任何未成年人都不得出现在恋爱或性相关的描写里；全文不写露骨的性描写。"""

JSON_ONLY = "只输出一个 JSON 对象，不要解释，不要代码块。所有文字使用简体中文，字符串里的引号用「」。"


def dossier_facts(dossier: Dossier) -> str:
    """访谈里说过的具体事实。只在写履历时给出：日常生活从写好的履历里回忆，不必每次都带上。"""
    return bullet(dossier.facts, empty="（没有额外的事实）")


def dossier_text(dossier: Dossier, today: date) -> str:
    rows = [
        ("姓名", dossier.name), ("性别", dossier.gender),
        ("生日", f"{dossier.birth_date}（今天 {today.isoformat()}，{dossier.age_on(today)} 岁）"),
        ("世界观", dossier.world), ("出生成长地", dossier.hometown), ("现居地", dossier.city),
        ("身份", dossier.occupation), ("家庭", dossier.family), ("性情", dossier.nature),
        ("脾气与习惯", dossier.temperament), ("喜好", dossier.likes), ("外貌", dossier.appearance),
        ("人生转折", dossier.turning_points), ("基调", dossier.tone), ("其他", dossier.extra),
        ("绝不触碰", dossier.taboos),
    ]
    return "\n".join(f"{label}：{value}" for label, value in rows if value)


def friend_line(friend: Friend, today: date) -> str:
    """一位朋友的单行名片，供排日程与织事使用。"""
    seen = f"{(today - friend.last_contact).days} 天前联系过" if friend.last_contact else "还没有近期联系"
    reach = "住在外地，见面要专程过去" if friend.needs_travel else "能随时见面"
    channel = {"online": "主要在网上", "offline": "主要当面", "both": "网上和当面都有"}[friend.channel]
    parts: List[str] = [
        f"[{friend.id}] {friend.name}（{friend.relation}，亲近度 {friend.closeness}）",
        friend.occupation, friend.personality, f"{channel}；{friend.city or '城市不详'}，{reach}", seen,
    ]
    return "；".join(part for part in parts if part)


def bullet(lines: Iterable[str], empty: str = "（无）") -> str:
    text = "\n".join(f"- {line}" for line in lines if line)
    return text or empty
