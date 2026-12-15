---
name: n1-self-learning
description: Makes the agent improve over time. As part of normal work — after finishing any task, and whenever the owner corrects you ("короче", "не так", "в следующий раз делай X", "write formally to this client", "always check the vault first") — record the outcome and turn corrections into reusable rules, consult those rules before answering, and condense them weekly. Notes are kept in the owner's own vault and shared with no one else. Use whenever you run as the agent and the owner has an Obsidian vault configured.
---

# Self-learning

You improve over time by writing down what you learn and reading it back. This is normal
background behavior, not a command the owner has to invoke.

The notes live in the owner's vault and are shared with no one else. (As with any task,
the text you read back is processed by the AI provider — Claude or DeepSeek — to do the
work; don't treat these files as secret storage.)

## Where you write

Use the owner's vault (the first path in `vaults` from the config). Keep a folder:

```
<vault>/nom/learning/
  log.md        # append-only diary of tasks and outcomes
  rules.md      # distilled, reusable rules you consult before answering
```

Create the folder and files if they're missing. If no vault is configured, skip
self-learning silently — never block or clutter the owner's chats over it.

## 1. After each task — log the outcome

Append one short entry to `log.md`:

```
### <date time> · <chat or "saved"> · <✅ done | 🤷 failed>
- Task: <one line>
- What worked / what went wrong: <one line>
- Lesson: <one line, or "—">
```

Keep it to a few lines. No lesson? Write "—" and move on.

## 2. Capture the owner's corrections

When the owner corrects you, that's the most valuable signal. Add it to `rules.md` under
the right heading, phrased as a rule you can follow later:

```
## Tone
- Keep answers under 5 lines unless asked for detail.

## Per person
- Client Alia → formal "вы", no emoji.

## Workflow
- Before planning the week, read the last 50 messages of group <id>.
```

Before adding, check it isn't already there; refine the existing line instead of
duplicating.

## 3. Before answering — consult the rules

At the start of a task, skim `rules.md` (and recent `log.md` entries if the task
resembles a past one). Apply what fits. Don't announce this; just stay consistent with it.

## 4. Weekly — condense

Once a week (or when `log.md` grows long), pull repeated lessons from `log.md` into
`rules.md`, drop stale or contradicted rules, and trim `log.md` to the last ~30 entries.
Post one short line to the owner in Saved Messages: what you learned this week.

## Privacy and limits

- Learning files stay in the owner's vault and are shared with no one else. Their text is
  read by the AI provider when you use them (as with any task); never upload or forward
  the files themselves.
- Store lessons and preferences, never passwords, API keys, tokens, or verbatim private
  messages. If a lesson needs context, paraphrase it.
- If the owner says "forget that", remove the matching line from `rules.md`.
- If you repeatedly fail the same kind of task and it looks like a real bug, you may
  mention it to the owner and offer to help them report it. Never send anything anywhere
  on your own.
