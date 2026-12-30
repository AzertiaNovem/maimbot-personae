"""解牌。解牌者故意只认识角色的皮毛：太熟的人会把一切解释得合情合理，也就没有意外了。

``read`` 的参数只有基本资料、场面和牌，履历、朋友、近况都没有入口。
"""

from dataclasses import dataclass
from typing import List

from ..llm import Models
from ..models import BasicProfile, Cast, EventSeed, PlaceKind
from ..prompts import JSON_ONLY

_INTENSITY = {
    "平淡": "事情的分量很轻，过后别人都不会留意，但要怪得具体。",
    "适中": "足够让人当晚想起来，值得讲给朋友听，但不会改变生活。",
    "戏剧化": "场面可以大，可以狼狈，可以险，结局不必圆满。",
}


@dataclass(frozen=True)
class Scene:
    """这段时间的场面，只有类别，没有店名、人名。"""

    time_of_day: str
    place_kind: PlaceKind
    accompanied: bool
    minutes: int


def cast_text(cast: Cast) -> str:
    cards = "\n".join(
        f"- {card.position}：{card.name}{'（逆位）' if card.reversed else ''}——{card.meaning}" for card in cast.cards)
    return f"{cards}\n兆词：{'、'.join(cast.omens)}"


def scene_text(scene: Scene) -> str:
    company = "有人同行" if scene.accompanied else "独自一人"
    return f"{scene.time_of_day}，{scene.place_kind}，{company}，大约 {scene.minutes} 分钟"


async def read(models: Models, cast: Cast, profile: BasicProfile, scene: Scene, *,
               taboos: str, intensity: str, temperature: float) -> EventSeed:
    system = f"""你是替人解牌的。你和问卜的人素不相识，只知道一张名片上的内容。
把三张牌和三个兆词读成一件接下来真的会发生的事。

- 起因是事情怎么开始，变故是它怎么拐弯，余味是最后剩下什么。
- 按字面读。兆词必须作为实物、声音或地点真的出现，至少用上两个，不要解释成比喻。
- 不要替这件事找理由，不要让它“正好符合”这个人的身份和爱好。牌说什么就是什么。
- 不要写成梦、幻觉、误会一场、超能力或命中注定。事情要在现实里说得通，只是很少有人碰上。
- 同行的人只写“同行的人”，不要编名字，也不要猜测来历。
- {_INTENSITY[intensity]}
- bones 是这件事的三根骨头：三个少了就不成立的具体事实，每个 8 到 25 字，要包含看得见的人或物，不写心情。
{f'- 绝对不碰这些题材：{taboos}' if taboos else ''}
{JSON_ONLY}
格式：{{"headline": "一句话", "happening": "经过，150 字左右", "twist": "拐弯的那一下", "strange_detail": "一个说不清的细节", "mood": "余味", "bones": ["", "", ""]}}"""
    user = f"""名片：{profile.name}，{profile.gender or '性别未写'}，{profile.age} 岁，{profile.occupation}，住在{profile.city}。{profile.nature}
场面：{scene_text(scene)}

抽到：
{cast_text(cast)}"""

    def check(seed: EventSeed) -> List[str]:
        problems = [f"第 {index} 根骨头要写成 6 到 40 字的具体事实"
                    for index, bone in enumerate(seed.bones, 1) if not 6 <= len(bone) <= 40]
        if len(seed.happening) < 50:
            problems.append("happening 太短，看不出经过")
        return problems

    return await models.structured("interpreter", system, user, EventSeed, check=check, temperature=temperature)
