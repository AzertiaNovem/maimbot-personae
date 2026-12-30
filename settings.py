"""插件配置模型：配置结构、默认值与 WebUI 设置页。"""

from typing import List, Literal

from maibot_sdk import Field, PluginConfigBase


class PluginSection(PluginConfigBase):
    __ui_label__ = "插件"
    __ui_order__ = 0

    config_version: str = Field(default="1.0.0", description="配置版本")
    enabled: bool = Field(default=True, description="是否启用插件", json_schema_extra={"label": "启用"})


class ModelsSection(PluginConfigBase):
    """每一步使用的模型。可填 MaiBot 的模型任务名（如 planner、replyer、utils）或具体模型名。

    填具体模型名时，超时与最大 Token 仍沿用这一步默认的任务：写履历、解牌、织事是“回复”，排日程是“规划”，归档是“工具”。
    """

    __ui_label__ = "模型"
    __ui_order__ = 1

    builder: str = Field(default="replyer", description="撰写履历", json_schema_extra={
        "label": "写履历", "hint": "访谈提问、角色档案、人生纲要、朋友与逐年记录。建议用文笔好、上下文长的模型。"})
    planner: str = Field(default="planner", description="安排每天", json_schema_extra={
        "label": "排日程", "hint": "清晨的草稿，以及每段时间开始时的落实。"})
    interpreter: str = Field(default="replyer", description="解读牌面", json_schema_extra={
        "label": "解牌", "hint": "只看得到角色的基本资料。换成与“织事”不同的模型，意外感更强。"})
    weaver: str = Field(default="replyer", description="把解读织进生活", json_schema_extra={"label": "织事"})
    compactor: str = Field(default="utils", description="整理日、月、年记录", json_schema_extra={"label": "归档"})
    interpreter_temperature: float = Field(default=1.0, ge=0.0, le=2.0, description="解牌温度",
                                           json_schema_extra={"label": "解牌温度", "step": 0.1})


class LifeSection(PluginConfigBase):
    __ui_label__ = "日常生活"
    __ui_order__ = 2

    timezone: str = Field(default="Asia/Shanghai", description="角色所在时区", json_schema_extra={"label": "时区"})
    day_start: str = Field(default="05:30", description="一天从几点算起，熬夜会算在前一天", json_schema_extra={
        "label": "一天的开始", "placeholder": "05:30"})
    max_stories_per_day: int = Field(default=3, ge=0, le=6, description="每天最多抽几次牌", json_schema_extra={
        "label": "每日奇遇上限", "hint": "是否真的发生由模型在每段时间开始时决定，这里只是上限。"})
    intensity: Literal["平淡", "适中", "戏剧化"] = Field(default="适中", description="奇遇的戏剧程度",
                                                    json_schema_extra={"label": "戏剧程度"})
    allow_irreversible: bool = Field(default=False, description="允许死亡、重伤、绝交等无法挽回的事",
                                     json_schema_extra={"label": "允许不可挽回的事"})


class AbsenceSection(PluginConfigBase):
    __ui_label__ = "不在线的时候"
    __ui_order__ = 3

    mode: Literal["silent", "soft"] = Field(default="silent", description="忙的时候是否真的不回消息", json_schema_extra={
        "label": "忙碌方式", "hint": "silent：忙时真的不回，回来再看未读；soft：不拦截，只告诉模型它在忙。"})
    scope: Literal["all", "private", "group"] = Field(default="all", description="在哪些聊天里生效",
                                                     json_schema_extra={"label": "生效范围"})
    max_silence_minutes: int = Field(default=90, ge=10, le=600, description="除睡觉外，最长多久一定会看一次手机",
                                     json_schema_extra={"label": "最长沉默（分钟）"})
    sleep_silent: bool = Field(default=True, description="睡着时不回消息", json_schema_extra={"label": "睡觉时不回"})


class RetentionSection(PluginConfigBase):
    __ui_label__ = "挽留"
    __ui_order__ = 4

    independence: int = Field(default=50, ge=0, le=100, description="越高越不容易被留下来", json_schema_extra={
        "label": "独立程度", "hint": "被挽留时由程序掷骰决定去留，这个值影响概率。"})


class SharingSection(PluginConfigBase):
    __ui_label__ = "主动分享"
    __ui_order__ = 5

    stream_ids: List[str] = Field(default_factory=list, description="愿意主动讲见闻的聊天", json_schema_extra={
        "label": "分享给谁", "x-widget": "chat-stream", "hint": "留空则从不主动开口，被问到时仍会讲。"})
    daily_limit: int = Field(default=2, ge=0, le=10, description="每天最多主动分享几件事",
                             json_schema_extra={"label": "每日上限"})
    min_gap_minutes: int = Field(default=120, ge=10, le=1440, description="两次分享的最短间隔",
                                 json_schema_extra={"label": "最短间隔（分钟）"})
    quiet_start: str = Field(default="23:30", description="从几点起不再主动开口", json_schema_extra={"label": "安静开始"})
    quiet_end: str = Field(default="08:00", description="几点后可以主动开口", json_schema_extra={"label": "安静结束"})


class ChatSection(PluginConfigBase):
    __ui_label__ = "聊天"
    __ui_order__ = 6

    inject: bool = Field(default=True, description="聊天时让麦麦知道自己正在过什么日子",
                         json_schema_extra={"label": "带着生活聊天"})
    excluded_stream_ids: List[str] = Field(default_factory=list, description="完全不受本插件影响的聊天", json_schema_extra={
        "label": "排除的聊天", "x-widget": "chat-stream", "hint": "不注入生活状态，也不提供本插件的工具。"})


class PhotosSection(PluginConfigBase):
    __ui_label__ = "照片"
    __ui_order__ = 7

    provider: Literal["none", "art_journal", "openai"] = Field(default="none", description="用什么生成照片",
                                                              json_schema_extra={
        "label": "生图方式", "hint": "art_journal：已安装的麦麦绘卷插件；openai：自填的 OpenAI 兼容图片接口。"})
    max_per_event: int = Field(default=2, ge=1, le=4, description="每件事最多几张", json_schema_extra={"label": "每件事上限"})
    style: str = Field(default="手机随手拍的生活照，自然光，构图随意，画面里没有文字", description="附加在每张照片描述后的风格",
                       json_schema_extra={"label": "画面风格"})
    art_model_id: str = Field(default="", description="麦麦绘卷的模型 ID，留空用它的默认模型",
                              json_schema_extra={"label": "绘卷模型 ID"})
    base_url: str = Field(default="https://api.openai.com/v1", description="OpenAI 兼容接口地址，不含 /images/generations",
                          json_schema_extra={"label": "接口地址"})
    api_key: str = Field(default="", description="接口密钥", json_schema_extra={"label": "密钥", "x-widget": "password"})
    model: str = Field(default="", description="图片模型名", json_schema_extra={"label": "图片模型"})
    size: str = Field(default="1024x1024", description="图片尺寸", json_schema_extra={"label": "尺寸"})
    timeout_seconds: int = Field(default=300, ge=30, le=900, description="单张照片最长等待",
                                 json_schema_extra={"label": "超时（秒）"})


class PersonaeConfig(PluginConfigBase):
    plugin: PluginSection = Field(default_factory=PluginSection)
    models: ModelsSection = Field(default_factory=ModelsSection)
    life: LifeSection = Field(default_factory=LifeSection)
    absence: AbsenceSection = Field(default_factory=AbsenceSection)
    retention: RetentionSection = Field(default_factory=RetentionSection)
    sharing: SharingSection = Field(default_factory=SharingSection)
    chat: ChatSection = Field(default_factory=ChatSection)
    photos: PhotosSection = Field(default_factory=PhotosSection)
