# pi-skill-mode

A [Pi](https://pi.dev) extension that keeps one skill active for a whole session.

Pi's `/skill:name` command puts a skill into a single message. `pi-skill-mode` adds the skill's instructions to the system prompt on every request, until you switch or turn it off. Use it for instructions you want the model to follow all the time, such as a working style or a review checklist.

No skill is active after you install it. You pick one when you want it, and you can save one as your default.

## Requirements

- Pi. Tested with 1.12.0 on Linux. Other versions and operating systems are untested.
- At least one skill that Pi can find. A skill is a folder with a `SKILL.md` file.

## Install

```bash
pi install git:github.com/GabrielArpini/pi-skill-mode
```

To get a newer version, run `pi update --extensions`.

To try it for one run without installing:

```bash
pi -e git:github.com/GabrielArpini/pi-skill-mode
```

## Quick start

If you have no skill yet, create one:

```bash
mkdir -p ~/.pi/agent/skills/plain-english
cat > ~/.pi/agent/skills/plain-english/SKILL.md <<'SKILL'
---
name: plain-english
description: Answer in short, plain sentences.
---

Answer in short sentences. Avoid jargon.
SKILL
```

Then start Pi and run:

```
/skill-mode plain-english
```

The status bar shows `Mode: plain-english`. To load it in every new session, run:

```
/skill-mode default plain-english
```

## Commands

| Command | Effect |
| --- | --- |
| `/skill-mode` | Pick a skill for this session |
| `/skill-mode <name>` | Use that skill for this session |
| `/skill-mode off` | Turn the mode off for this session |
| `/skill-mode default` | Pick the default skill |
| `/skill-mode default <name>` | Save the default and use it now |
| `/skill-mode default off` | Remove the default. The current session does not change |
| `pi --skill-mode <name>` | Start with that skill |

## Config

The default is saved in `skill-mode.json` in your Pi config directory, usually `~/.pi/agent/skill-mode.json`:

```json
{ "defaultSkill": "plain-english" }
```

You can edit the file by hand. Without it, sessions start with no mode. If the file is invalid, the extension reports an error and leaves the file unchanged.

## Which skill a session gets

1. `--skill-mode`, when Pi starts and after `/new`.
2. Otherwise, the choice saved in the session, including `off`.
3. Otherwise, the default from the config file.

A session reads the default when it opens, so changing the default does not affect sessions already open. It saves its skill on the first prompt, even when the skill came from the default. Changing the default later does not change that session. A session that never had a skill picks up the current default when you resume it.

`/resume`, `/fork` and `/tree` restore the choice saved at that point in the session. `/new` starts again from the flag or the default.

## Errors

If `--skill-mode` or the default names a skill that does not exist, the session runs with no mode and you see an error. The status bar shows `Mode: unavailable`.

A wrong `--skill-mode` name does not change the choice saved in the session, so `/reload` or a later resume brings it back.

If you mistype a name in `/skill-mode <name>`, you see an error and the current mode stays.

If `skill-mode.json` is invalid, fix or delete it by hand. `/skill-mode default` will not overwrite it.

In print mode (`pi -p`), a wrong `--skill-mode` name also makes Pi exit with status 1. A missing default prints a warning and does not change the exit status.

A default that names a project skill works only in that project.

## Limitations

- **The skill text is a snapshot.** The extension reads `SKILL.md` when you select the skill. After editing the file, select it again.
- **`off` and `default` are command words.** `/skill-mode <name>` cannot select a skill with either name.
- **Wait for the model to finish.** The mode cannot change while a run is active.
- **Pickers need the interactive UI.** Elsewhere, give the name, as in `/skill-mode <name>`.
- **`--skill-mode` cannot turn a default off.** It only takes a skill name.

## Security and privacy

A skill is a set of instructions for a model that can run commands. Read a skill before you use it.

- **Session files contain the skill text and its full path.** The path often includes your user name. Check before you share a session.
- **A session file controls these instructions.** Resuming a session applies the skill text stored in it, even if someone edited the file. Only open session files you trust.

The extension makes no network requests. It reads the selected `SKILL.md` and reads and writes `skill-mode.json`.

## How it works

The extension adds the skill as a system prompt section named `active_skill_mode`. Some models receive prompt changes as additional messages, which would leave the previous skill in the conversation. Before each request the extension removes those older copies.

The skill stays when other extensions add prompt sections or add text to the system prompt. An extension that runs after this one and replaces the whole prompt with its own text drops the skill.

## Uninstall

```bash
pi remove git:github.com/GabrielArpini/pi-skill-mode
rm -f ~/.pi/agent/skill-mode.json
```

## Development

```bash
git clone https://github.com/GabrielArpini/pi-skill-mode
cd pi-skill-mode
python3 test/e2e.py
```

The test needs Python 3 and `pi` on your `PATH`. It runs `pi` with a temporary home directory and a fake model on localhost. It does not read your config or call a real model.

## License

[MIT](LICENSE)
