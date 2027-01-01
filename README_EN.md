# Personae (人间履历)

[中文](README.md)

A plugin for [MaiBot](https://github.com/Mai-with-u/MaiBot). One interview gives your bot a year-by-year past and a circle of friends. Once activated, it lives its own life in real time, runs into things nobody planned, takes photos, and tells you about the ones it likes.

Requires MaiBot 1.5.x. Prompts, stories and the interface are in Chinese.

## What it does

**It has a past.** Answer a few opening questions in the WebUI, then sit for an interview with no question limit: each round follows up on your answers until the interviewer has enough to write from, or you say it is enough. Then approve a character dossier. The plugin then writes a life outline, the friends, and a record for every single year: when, what it did, what it went through, who was there, which detail stuck. When the conversation turns to its past, the bot looks these up instead of improvising.

**It has friends.** Each one has a detailed story of how they met, a way of getting along, a closeness score, a manner of speaking, and is either online, offline or both. A friend in another city can only be met in person if a trip is actually planned.

**Days happen gradually.** The morning produces only a rough sketch. Each part of the day is settled when its time comes, sometimes differently from the plan, and only then is it decided whether a story happens. Episodes and photos appear one by one: ask at 8pm and it knows only what has happened by 8pm.

**It gets surprised.** For a story, code draws three tarot cards and three omen words with true randomness. They are read by a model that has seen only a "business card" of the character. It knows nothing of the biography or the friends, so it cannot explain everything away sensibly. A second model, which knows everything, weaves that reading into the bot's life and has to prove that three key facts survived. Otherwise it must rewrite.

**It is not waiting for you.** During a film, an exam or sleep it really does not answer. Afterwards it looks at unread messages and decides whether to reply. You can ask it to stay. Sometimes it will, sometimes it won't: code rolls for it, weighing the commitment, how much you need it, and its independence. Each plan is rolled once, so pleading does not help. If you make clear that it is a real emergency, it always stays, and will drop what it is doing to look at its phone.

**It reaches out.** While living its day it may think of you: a passing remark, something you mentioned, a strange thing that just happened, or a film to watch together. The thought comes from its life; whether it speaks depends on how the two of you get along. It reads your recent chats to learn who usually starts, how far jokes go and how often is welcome, and you can spell it out yourself. If you don't answer, it waits longer each time instead of chasing you.

**It keeps dates.** It can invite you, or you can invite it. Once agreed, the time is set aside in its day, it turns up on time, and it remembers what you did together. If something gets in the way, it comes to apologise.

**It travels.** Long-term plans such as trips, visits and exams can come from the bot, from an event, from a chat, or from you. During a trip its days take place there.

**It remembers.** Days become diary entries, then months, then years. A finished year has the same form as the interview-written ones and is recalled the same way.

## Getting started

1. Install from the plugin market in the WebUI, or clone this repository into your bot's `plugins/` directory and restart.
2. Open **人间履历** in the sidebar, choose **新建角色** (new character), and work through interview, dossier and life story. Leave a question empty to skip it. You can keep talking after the interviewer is satisfied, or stop before it is. Everything you said is listed in the dossier and used when the life story is written. Writing runs in the background; if interrupted, press the button again to continue.
3. Review **年表** (timeline) and **朋友** (friends). Edit anything, or rewrite a single year or person.
4. Press **启用** (activate). Its life starts at that moment.
5. To let it contact you, choose chats under **主动找人** in the plugin settings, then open the **你们** tab to see how it understands your relationship and add what to call you and where the limits are. **With none chosen it never speaks first**, but still answers when asked.

## Photos

Off by default. In the settings under **照片**:

- `art_journal` uses the installed [mais_art_journal](https://github.com/1021143806/mais_art_journal) plugin with its models and character reference picture, which keeps selfies more consistent.
- `openai` uses any OpenAI-compatible image endpoint: base URL, key and model name.

## Cost

| | Approximate model calls |
|---|---|
| Interview (once) | 1 per round, plus about 2 for the dossier; longer talks need more |
| Writing the life story (once) | age + friends + 3, e.g. about 30 for a 22-year-old with 5 friends |
| Per day | about 10 to 14, including 2 per story, plus 2 to 5 for each person it may contact |

Every step can use its own model. The cheapest savings are a small model for planning and archiving, or a lower daily story limit. Using two different models for reading and weaving makes the surprises stronger.

While the bot is away, each new private message still triggers one MaiBot planning call; it just does not answer.

## Timeouts while writing

A reasoning model can take minutes for one year or the life outline. The limits are MaiBot model settings, which a plugin is not allowed to change:

1. **强制流式** (force streaming): edit the model you use, turn on 高级设置, then 强制流式. Text arrives as it is written, so the connection isn't dropped for being silent.
2. **Task timeout:** under 分工, open 回复 and raise 超时, for example to 600 seconds. It limits the whole answer, streamed or not. If you set another task for 写履历, change that one; if you entered a model name, 回复 still applies.
3. If it still disconnects, raise the provider's own 超时.

Finished parts are kept. After changing the settings, press 接着写 to continue.

## Good to know

- **Do not combine it with another schedule plugin** such as MaiTrace, mai-life or autonomous planning. Two lives contradict each other. The page warns when it finds one.
- The life story, friends and events can come up in any chat, so the plugin never writes anyone's chat content into them.
- For chats you allow it to contact, the last month of messages is sent to your configured model to learn how you get along. The result is used only in that chat. Other chats are not analysed.
- Days when MaiBot was not running get one short, ordinary summary. No events are invented for them.
- `忙碌方式` set to `soft` turns real silence off. The longest silence outside sleep is 90 minutes by default.
- Data lives in `data/plugins/azertianovem.maimbot-personae/`. Back up `personae.db` and `photos/`.
- All of this is fiction. If someone relies on the bot for company, consider `soft` mode, and make sure they know it is a program.

## Licence

[MIT](LICENSE)
