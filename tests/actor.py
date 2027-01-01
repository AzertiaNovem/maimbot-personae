"""照着提示词作答的替身模型。它只能用提示词里写明的信息，因此也顺带检验提示词是否给够了材料。"""

from random import Random
from typing import Any, Dict, List

import json
import re


class Actor:
    def __init__(self, rng: Random | None = None) -> None:
        self.rng = rng or Random(11)
        self.log: List[str] = []

    def answer(self, system: str, user: str) -> str | None:
        """不是本插件的提示词时返回 None。"""
        for mark, reply in (
            ("你在采访一位作者", self.next_round), ("把下面这次访谈整理成角色档案", self.dossier),
            ("摘出作者说过的事实", self.facts),
            ("为一个角色规划从", self.outline), ("位现在仍有往来的朋友", self.roster), ("把一位朋友写成活生生的人", self.friend),
            ("作为它日后回忆的依据。读者是角色自己", self.year), ("你替一个角色安排它自己的一天", self.sketch),
            ("时间走到了一段新的安排", self.settle), ("你是替人解牌的", self.read), ("一位素不相识的解牌人", self.weave),
            ("此刻的心思。日子过着过着", self.decide), ("看出他们实际的相处模式", self.observe),
            ("把一天的流水整理成日记", self.day), ("天没有留下记录", self.gap), ("把一个月的日记并成一段", self.month),
            ("把一整年并成一份年度记录", self.whole_year)):
            if mark in system:
                self.log.append(reply.__name__)
                return "好的，结果如下：\n```json\n" + json.dumps(reply(system, user), ensure_ascii=False) + "\n```"
        return None

    # ------------------------------------------------ 履历

    ROUNDS = [["从泉州搬到杭州是哪一年？", "是谁先提出来的？"], ["它有没有一件到现在都没跟家里说的事？"], ["那把口琴后来去了哪里？"]]

    def next_round(self, system: str, user: str) -> Dict[str, Any]:
        """问完三轮就觉得够了；作者还想聊时总能再想出新的。"""
        asked = user.count("追问：")
        for questions in self.ROUNDS:
            if f"追问：{questions[0]}" not in user:
                return {"enough": False, "questions": questions, "note": "搬家和家里的事还不太清楚。"}
        if "作者还想继续聊" in system:
            return {"enough": False, "questions": [f"第 {asked + 1} 个问题：它最近一次哭是什么时候？"], "note": "那再聊聊没说到的。"}
        return {"enough": True, "questions": [], "note": "从泉州到杭州的来龙去脉都清楚了，可以动笔了。"}

    def facts(self, _system: str, user: str) -> Dict[str, Any]:
        return {"facts": [f"{question.rstrip('？')}：{answer}" for question, answer in re.findall(r"问：(.+)\n答：(.+)", user)]}

    def dossier(self, _system: str, user: str) -> Dict[str, Any]:
        name = re.search(r"问：它叫什么名字？\n答：(.+)", user).group(1)
        return {"name": name, "gender": "女", "hometown": "福建泉州", "city": "杭州", "occupation": "大三，读城市规划",
                "family": "父亲开五金店，母亲是小学老师，有一个小五岁的弟弟", "nature": "慢热，好奇心重，嘴硬心软",
                "temperament": "答应的事一定做到，讨厌别人替她做决定，紧张时会数台阶", "likes": "旧地图、晚班公交、酸的东西；讨厌临时改时间",
                "appearance": "齐肩黑发，左眉有一道浅疤，个子不高", "turning_points": "十四岁随母亲搬到杭州", "tone": "平静里带点荒诞",
                "friend_wishes": "要有一位网友和一位住在外地的朋友", "extra": "", "world": "现实当代"}

    def outline(self, system: str, user: str) -> Dict[str, Any]:
        first, last = map(int, re.search(r"从 (\d{4}) 年到 (\d{4}) 年", system).groups())
        cut = [first, first + (last - first) // 3, first + 2 * (last - first) // 3, last]
        return {
            "chapters": [{"start_year": cut[0], "end_year": cut[1], "theme": "海边的五金店", "place": "泉州", "key_points": ["跟着父亲看店"]},
                         {"start_year": cut[1] + 1, "end_year": cut[2], "theme": "搬进有很多桥的城市", "place": "杭州", "key_points": ["转学"]},
                         {"start_year": cut[2] + 1, "end_year": cut[3], "theme": "图纸和晚班车", "place": "杭州", "key_points": ["读城市规划"]}],
            "threads": ["一把被没收又找回来的口琴", "和弟弟关于谁先搬走的旧账"]}

    def roster(self, system: str, _user: str) -> Dict[str, Any]:
        count = int(re.search(r"恰好 (\d+) 位", system).group(1))
        last = int(re.search(r"到 (\d{4}) 之间", system).group(1))
        people = [("周渡", "both", "杭州", False), ("阿鳐", "online", "哈尔滨", True), ("苏苓", "both", "成都", True),
                  ("许嘉禾", "offline", "杭州", False), ("老傅", "both", "杭州", False), ("陈一诺", "online", "广州", True)]
        return {
            "friends": [{"name": name, "met_year": last - 1 - index, "channel": channel, "city": city, "needs_travel": travel,
                         "sketch": "在一次尴尬的误会里认识"} for index, (name, channel, city, travel) in enumerate(people[:count])]}

    def friend(self, _system: str, user: str) -> Dict[str, Any]:
        name, year = re.search(r"现在要写的人：(.+?)，(\d{4}) 年相识", user).groups()
        return {
            "gender": "女" if name in ("阿鳐", "苏苓") else "男", "age_note": "同龄", "occupation": "学生", "personality": "嘴快，心细，见不得冷场",
            "how_met": f"{year} 年十月，两个人同时伸手去拿图书馆最后一本旧城地图。{name}先开口，说的是“你拿反了”。为了证明没有拿反，"
                       f"两人在走廊里把地图铺开看了四十分钟，直到保安来关灯。临走时谁都不肯把书让给对方，最后约好一人一周，轮着借。"
                       f"还书那天{name}在扉页夹了一张画错的公交线路图，从此就熟了。",
            "getting_along": "平时互相挑刺，真有事时一个电话就到。吵架从不隔夜，先低头的人请一碗面。有个不成文的规矩：不问对方家里的事，除非对方先说。",
            "relation": "轮流借一本书的人", "closeness": 55 + len(name) * 7, "appearance": "短发，戴细框眼镜，右手总有墨水印",
            "speech": "爱用反问句，说完自己先笑", "shared_memories": [f"{year} 年一起坐错末班车，走了九公里回来", "下雪天给天桥上的狮子戴过帽子"]}

    def year(self, _system: str, user: str) -> Dict[str, Any]:
        year = re.search(r"现在写：(\d{4})", user).group(1)
        met = re.search(r"这段时间里新认识的：(.+)", user).group(1)
        names = [] if met == "没有" else met.split("、")
        moments = [
            {"when": "二月", "did": "跟着大人去看了一次退潮", "underwent": "鞋被泥吸住，光着一只脚走回来", "people": ["爸爸"],
             "feeling": "又气又想笑", "detail": "那只鞋第二年退潮时又露了出来"},
            {"when": "七月", "did": "把店里的螺丝按大小排了整整一墙", "underwent": "弟弟一伸手全混在了一起", "people": ["弟弟"],
             "feeling": "哭完发现混着更好看", "detail": "有一颗怎么都找不到配对的螺母"},
            {"when": "十一月", "did": "在天台练口琴" if int(year) > 2015 else "第一次自己坐公交", "underwent": "被人当众纠正",
             "people": names or ["邻居"], "feeling": "脸烫了一路", "detail": "车窗上有别人画的笑脸"}]
        return {"title": f"{year[-2:]} 年的那只鞋", "place": "泉州" if int(year) < 2018 else "杭州",
                "summary": f"{year} 年没有大事。家里的店照常开门，她学会了几样没什么用的本领，也为几件小事记恨了很久。",
                "moments": moments, "open_threads": ["那颗没有配对的螺母"]}

    # ------------------------------------------------ 日子

    @staticmethod
    def _friends(user: str) -> List[Dict[str, Any]]:
        return [{"id": key, "name": name, "near": "今天能当面见" in rest, "days": int(days.group(1)) if (days := re.search(r"(\d+) 天前联系", rest)) else 99}
                for key, name, rest in re.findall(r"- \[(friend_\w+)\] (\S+?)（(.+)", user)]

    def sketch(self, system: str, user: str) -> Dict[str, Any]:
        begin = re.search(r"从 (\d\d:\d\d) 排到", system).group(1)
        friends = sorted(self._friends(user), key=lambda item: -item["days"])
        near = [item for item in friends if item["near"]]
        away = re.search(r"人在(\S+?)。", user).group(1)
        trip = "进行中，第" in user
        weekend = "星期六" in user or "星期日" in user
        choice = self.rng.choice((["with_friend"] if near else []) + ["go_alone"] + (["online_friend", "stay_in"] if friends else ["stay_in"]))
        evening = {
            "with_friend": {"title": f"和{near[0]['name']}去吃夜宵" if near else "", "kind": "social", "place_kind": "餐饮店", "company_mode": "in_person",
                            "company": [near[0]["id"]] if near else [], "commitment": 2, "attention": "away"},
            "go_alone": {"title": "坐一趟没坐过的晚班公交", "kind": "leisure", "place_kind": "交通工具", "attention": "glance"},
            "online_friend": {"title": f"和{friends[0]['name']}连麦看电影" if friends else "", "kind": "social", "place_kind": "线上",
                              "company_mode": "online", "company": [friends[0]["id"]] if friends else [], "commitment": 1, "attention": "glance"},
            "stay_in": {"title": "在屋里整理旧地图", "kind": "leisure", "place_kind": "家里"}}[choice]
        duty = {"title": f"在{away}闲逛", "kind": "leisure", "place_kind": "街上"} if trip or weekend else {
            "title": "上课和画图", "kind": "duty", "place_kind": "学校", "commitment": 2, "attention": "glance"}
        plan = [("05:30", "07:40", {"title": "睡觉", "kind": "sleep"}), ("07:40", "08:20", {"title": "早饭", "kind": "meal", "place_kind": "餐饮店"}),
                ("08:20", "12:00", duty), ("12:00", "13:00", {"title": "午饭", "kind": "meal", "place_kind": "餐饮店", "company": [near[-1]["id"]] if near else [],
                                                                "company_mode": "in_person" if near else "none"}),
                ("13:00", "18:00", {**duty, "title": duty["title"] + "，下半场"}), ("19:00", "22:00", evening),
                ("22:00", "00:20", {"title": "洗漱，躺着看手机", "kind": "rest"}), ("00:20", "05:30", {"title": "睡觉", "kind": "sleep"})]

        def order(text: str) -> int:
            hour, minute = map(int, text.split(":"))
            return ((hour * 60 + minute) - 330) % 1440

        blocks = []
        for start, end, body in plan:
            finish = order(end) or 1440
            if finish > order(begin):
                blocks.append({"start": start if order(start) >= order(begin) else begin, "end": end, "intention": "照平常那样过", **body})
        plans = []
        if "去成都看苏苓" not in user and any(item["name"] == "苏苓" for item in friends) and not trip:
            year, month, day = map(int, re.search(r"今天：(\d+) 年 (\d+) 月 (\d+) 日", user).groups())
            from datetime import date, timedelta

            start = date(year, month, day) + timedelta(days=5)
            plans = [{"title": "去成都看苏苓", "kind": "visit", "start_date": start.isoformat(), "end_date": (start + timedelta(days=3)).isoformat(),
                      "city": "成都", "companions": [], "detail": "住在她家的沙发上"}]
        return {"theme": "照常的一天", "blocks": blocks, "evening": {"choice": choice if order(begin) < 930 else "stay_in", "reason": "想换换脑子"}, "new_plans": plans}

    def settle(self, system: str, user: str) -> Dict[str, Any]:
        title, kind, place, company = re.search(r"原本的安排：\S+ (.+?)（(\w+)，(.*?)，同伴：(.+?)，commitment", user).groups()
        ids = [item["id"] for item in self._friends(user) if item["name"] in company.split("、")]
        places = "家里|学校|工作场所|街上|餐饮店|商店|文娱场所|自然户外|交通工具|旅途中|线上"
        allowed = "story 必须为 false" not in system
        return {"title": title, "now_line": f"正在{title}，窗边的位子被人占了，只好换到靠门的那张桌子", "place": place,
                "place_kind": place if re.fullmatch(places, place) else "街上", "company": ids,
                "company_mode": "none" if not ids else "online" if "连麦" in title else "in_person",
                "attention": "away" if kind == "social" and "连麦" not in title else "glance" if kind in ("duty", "leisure") else "free",
                "end": "", "story": allowed and kind in ("social", "leisure") and self.rng.random() < 0.7, "story_reason": "夜里人少",
                "reach_out": {"want": self.rng.choice([0, 0, 1, 2]), "kind": "chat", "thought": f"{title}的时候想起上次聊到一半的话"}
                if "你在聊天软件里有来往的真人" in system else None}

    def decide(self, system: str, user: str) -> Dict[str, Any]:
        """晚上有空又还没约过，就约一次；否则随口说一句。"""
        thought = re.search(r"冒出的念头（.+?）：(.+)", user).group(1)
        hour = int(re.search(r"现在：.+ (\d\d):\d\d，你在", user).group(1))
        if "你们的约定：\n（无）" in user and hour < 15:
            year, month, day = map(int, re.search(r"现在：(\d+) 年 (\d+) 月 (\d+) 日", user).groups())
            return {"reach": True, "kind": "invite", "message": "晚点一起连麦听歌吧", "invitation": {
                "activity": "连麦听歌", "day": f"{year}-{month:02d}-{day:02d}", "start": "22:20", "end": "23:20", "meeting": "online"}}
        return {"reach": True, "kind": "chat", "message": thought}

    def observe(self, _system: str, _user: str) -> Dict[str, Any]:
        return {"name": "阿明", "relation": "聊得来的网友", "pattern": "对方晚上话多，喜欢听她讲怪事，约了基本会来。", "tempo": "经常", "enjoys": ["连麦听歌"]}

    def read(self, _system: str, user: str) -> Dict[str, Any]:
        omens = re.search(r"兆词：(.+)", user).group(1).split("、")
        cards = re.findall(r"- (?:起因|变故|余味)：(\S+?)(?:（逆位）)?——(.+)", user)
        return {"headline": f"{omens[0]}引出的一晚", "happening": f"先是看见{omens[0]}，没人认领。接着{cards[1][1]}。最后在{omens[1]}那里停下来，身边多了{omens[2]}。" * 2,
                "twist": cards[1][1], "strange_detail": f"{omens[2]}还是温的", "mood": cards[2][1][:12],
                "bones": [f"桌上出现了没人认领的{omens[0]}", f"有人坚持说{omens[1]}是他的", f"离开时口袋里多了{omens[2]}"]}

    def weave(self, system: str, user: str) -> Dict[str, Any]:
        first, last = re.search(r"at 在 (\d\d:\d\d) 到 (\d\d:\d\d) 之间", system).groups()
        bones = re.findall(r"^[123]\. (.+)$", user.split("三根骨头：")[1], re.M)
        company = re.search(r"这段时间：.*?同伴：(.+?)。", user).group(1)
        person = next((item for item in self._friends(user) if item["name"] in company.split("、")), None)
        begin, finish = (int(text[:2]) * 60 + int(text[3:]) for text in (first, last))
        finish += 1440 if finish <= begin else 0
        moments = [f"{(begin + (finish - begin) * part // 4) % 1440 // 60:02d}:{(begin + (finish - begin) * part // 4) % 60:02d}" for part in (1, 2, 3)]
        who = person["name"] if person else "旁边的人"
        photo = {"kind": "scene", "caption": "拍完手一直在抖", "prompt": "深夜的小店，一张空桌子，桌上放着一件奇怪的东西，昏黄灯光"} if "照片，其余写 null" in system else None
        online = person is not None and not person["near"]
        return {
            "title": bones[0][-6:], "opening": f"刚坐下，{who}还在找充电的插座。",
            "episodes": [
                {"at": moments[0], "title": "没人认领", "text": f"一抬头，{bones[0]}。问了一圈，谁都摇头，{who}说：“你别看我，我连自己的伞都看不住。”", "urge": 1},
                {"at": moments[1], "title": "他说是他的", "text": f"过了一会儿，{bones[1]}。说得很认真，连上面的划痕都背得出来，可明明不对。", "urge": self.rng.choice([1, 2, 3]), "photo": photo},
                {"at": moments[2], "title": "口袋", "text": f"出门走了半条街才发现，{bones[2]}。{who}看了半天，说先别扔，明天再害怕。", "urge": 1}],
            "outline": f"一个普通的晚上被一件没人认领的东西打乱。{bones[1]}，争了很久没有结果，散场的时候谁也说不清到底是谁的。",
            "bones": [{"index": index, "quote": bone} for index, bone in enumerate(bones, 1)],
            "participants": [{"friend_id": person["id"], "presence": "online" if online else "in_person"}] if person else [],
            "mood": "想笑又有点发毛", "tell_worth": 2, "irreversible": False,
            "closeness": [{"friend_id": person["id"], "delta": 1, "why": "一起遇上了怪事"}] if person else [], "new_plans": []}

    # ------------------------------------------------ 归档

    def day(self, _system: str, user: str) -> Dict[str, Any]:
        events = [line[2:] for line in user.split("当天的事：")[1].split("朋友：")[0].splitlines() if line.startswith("- ")]
        head = user.splitlines()[0]
        return {"title": events[0].split("：")[0] if events else "平常的一天", "highlights": [item.split("：")[0] for item in events],
                "summary": f"{head}" + ("".join(events)[:110] if events else "照常过去，没有特别的事。"), "friend_notes": {}}

    def gap(self, _system: str, user: str) -> Dict[str, Any]:
        return {"title": "没记下来的几天", "summary": f"{re.search(r'没有记录的日子：(.+)', user).group(1)}，照常上课、吃饭、睡觉。"}

    def month(self, _system: str, user: str) -> Dict[str, Any]:
        rows = user.splitlines()
        return {"title": f"{len(rows)} 天里的怪事", "summary": f"这个月从{rows[0][:10]}记到{rows[-1][:10]}，大半日子平常，夜里总有些说不清归属的东西。",
                "highlights": [row[:24] for row in rows[:5]]}

    def whole_year(self, _system: str, user: str) -> Dict[str, Any]:
        return {"title": "归属不明的一年", "place": "杭州", "summary": "这一年照常上课画图。" + user.replace("\n", " ")[:160],
                "moments": [{"when": "十二月", "did": "在小店里撞见没人认领的东西", "people": ["周渡"]}], "open_threads": ["那东西到底是谁的"]}


class ActorHost:
    """给 HostModels 用的 ctx.llm：走真实的 JSON 解析、校验与重写流程。"""

    def __init__(self, actor: Actor) -> None:
        self._actor = actor
        self.llm = self
        self.prompts: List[str] = []

    async def get_available_models(self) -> List[str]:
        return ["planner", "replyer", "utils"]

    async def generate(self, prompt: List[Dict[str, str]], **_options: Any) -> Dict[str, Any]:
        self.prompts.append(prompt[0]["content"] + "\n" + prompt[1]["content"])
        text = self._actor.answer(prompt[0]["content"], prompt[1]["content"])
        return {"success": text is not None, "response": text or "不认识的提示词"}
