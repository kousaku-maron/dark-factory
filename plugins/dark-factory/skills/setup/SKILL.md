---
name: setup
description: dark-factory を使い始める。足りない物だけを入れて設定し、止めたままの箱で仕事の一覧を見せ、返事をもらってから動かす。Bot のチャットで打つと、その Bot を箱の担当にする。
argument-hint: "[OWNER/REPO]"
disable-model-invocation: true
---

# Set up dark-factory

User request: $ARGUMENTS

Bring a repository to the point where its box runs, this bot is in charge of it, and `dark-factory doctor` finds no problem. The `dark-factory` command installs, updates, and checks. You choose the order, ask the questions, and write the settings. Talk to the user in the language they write in, or in Japanese when you cannot tell.

## Rules that hold in every step

- **Do only what is missing.** A box, an Automation, a file, or a setting that is there stays as it is, whoever made it. Add to it only what this repository needs, and show the change before you make it. The fix of a broken link may say to delete the link. Nothing else gets deleted.
- **Until the user says yes at the end of step 4, start no work.** Do not run `resume`, do not turn an Automation on or off, and do not register a service, also when a `fix` or a README says to.
- **Take the commands from the tool.** They are in the `fix` of each problem that `doctor --json` prints, and in the README of the installed version. They change between versions, so do not write them from memory.
- **Ask with choices**, in the tool for questions if you have one, or else as a numbered list in the chat. Put the choice you recommend first and say why. Ask only what you cannot find out, and put all of it into one round. Then wait. Silence or an unclear answer is a no.

## 1. See what is there

1. Find the bot. Its home is the nearest folder, from the current one upwards, that holds `bot.json`, and its ID is `bot:` followed by the `id` in that file. When there is none, say that `/dark-factory:setup` has to be typed in the chat of the bot that will be in charge, and stop.
2. Find the command: `dark-factory`, or `~/.dark-factory/bin/dark-factory`. When neither is there, install it as [the README](https://github.com/kousaku-maron/dark-factory/blob/main/apps/dark-factory/README.md) says. That puts the command in place and starts nothing.
3. Run `dark-factory doctor --json`. It changes nothing, and exits with 1 when it found a problem. When it prints no JSON because this version has no `doctor`, tell the user that `dark-factory update` is needed, and that a new version can also change how boxes that run now behave. Run it after their yes, or at once when there is no box. When the newest version has no `doctor` either, say so and stop: the setup needs a later release.
4. Read the README of the installed version: `https://raw.githubusercontent.com/kousaku-maron/dark-factory/v<version>/apps/dark-factory/README.md`, or with `main` when that tag does not exist. Read it whole. Read the README of a station, which it links to, once the station is chosen, or when you need it for a question.
5. Look for the box of this repository in the `config.yaml` of each box, and read which bots are in charge. Without a repository in the request, take the one whose box names this bot. Look at `status` for whether the box is paused.

When `doctor` finds no problem, and the box of this repository names this bot and is not paused, say so, with the last paragraph of this page, and stop. Ask nothing.

**When a box on this computer is not paused, starting the server or repairing something can start its work.** Before you do either, tell the user which box that is and ask whether you may `pause` it. On a no, stop.

## 2. Ask what to use

Ask only what step 1 did not answer:

- Which repository. Offer those you find in the settings of this bot and in `gh repo list`.
- Which stations. A box that is there keeps the ones it has. Say in one line each what it does and what it writes outside, and recommend those that work on this repository already and, of the others, the ones that write the least. Use several questions when one does not hold them all.
- What the chosen stations cannot work without, such as where the tickets are, as their READMEs say. When a setting lets one chosen station use what another found, such as fixing what a verification found, offer that too. Use the default for everything else, and name those defaults in your summary.

When the box names another bot, show that and ask who is to be in charge.

## 3. Put in what is missing

1. When there is no box, add it with this bot. It gets every station, so take out of its new `config.yaml` the ones the user did not choose.
2. Run `doctor --json`, apply the `fix` of a problem, and run it again, until only problems of the table are left.

   | Problem | What to do instead of its `fix` |
   |---|---|
   | `automation_missing` | Run its `fix` with `--disabled` added |
   | `automation_off`, `old_automation_on` | Leave it for step 5 |
   | `server_never_ran`, `server_not_running`, `server_gave_up` | Run `dark-factory serve` as a background task of this chat, until step 5 |

   When a `fix` needs a checkout of the repository, use the one that the scripts of this bot link to. When there is none, clone it to `~/dark-factory`. Ask the user to do what only they can, such as a login, and wait for it.
3. Write the settings of each station. In a file that was just made from an example, replace every example value or take it out. In a file that was there, add only what is missing for this repository.

   **When the station's own Automation is on and its settings lack this repository, adding it starts work at once.** Leave that for step 5, and say in step 4 that the list does not have the jobs of this station yet.

## 4. Show the jobs while the box is paused

Wait until `dark-factory status <name>` shows an answer of every station that is newer than your last change, which takes a minute or more. A station that then cannot be read, or a job that says a station stopped, means that a setting is wrong or missing: correct it and look again. When a correction decides which tickets or pull requests are left out, ask first.

Then show the user:

- The jobs in the order the box would start them, with the station, what it would do, and the pull request or issue. When there is none, say so and why: a station that never ran before first only records the pull requests or tickets that are there, as its README says, and works on what comes after. What fails there now stays as it is.
- Everything you put in and wrote, with the defaults you chose.
- What a yes does, one line each: the server and how it will be kept running, each Automation that goes on, each old one that goes off by its name, and `resume`. An old one is on, belongs to a bot of this box, and starts one of its stations by itself. `doctor` names it only after `resume`, so find it in `orca automations list --json`. Say which other repositories it works on that have no box, because nobody works on them after it is off.

Ask whether to start. Offer to register the server with the service manager, to have the user run `dark-factory serve` in a terminal of their own, or to leave the box paused. When a server runs that you did not start, offer only to start or to leave the box paused.

## 5. Start it, or leave it paused

**On a yes**, in this order:

1. End the server you started in step 3. Register the service as the README says, or wait until the user has started theirs. Do not overwrite a service file that is there and differs: show the difference and ask.
2. Turn on the Automation that gets the jobs of each bot of the box.
3. Turn off the old Automations you named. When settings had to wait for this, write them now, show the new list, and ask again. On a no to that, take these settings out, turn the old Automations on again, and leave the box paused.
4. Run `dark-factory resume <name>`.
5. Run `doctor` until it finds no problem. A server that has just started needs up to a minute.

When a step fails and you cannot put it right, run `pause`, turn the old Automations you turned off on again, and say what failed.

**On a no**, end the server you started in step 3 and change nothing else.

Finish with what runs now, or that the box is paused and no work starts. Say how to go on: type `/dark-factory:setup` again to start a box that is paused, `dark-factory pause <name>` to stop one that runs, and `dark-factory status` to look.
