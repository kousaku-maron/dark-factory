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

- **Do only what is missing.** A box, an Automation, a file, or a setting that is there stays as it is, whoever made it. Add to it only what this repository needs, and show the change before you make it. The fix of a broken link may say to delete the link. Except for that and for what step 5 takes out again, nothing gets deleted.
- **Until the user says yes at the end of step 4, start no work.** Do not run `resume`, do not turn an Automation on or off, and do not register a service, also when a `fix` or a README says to. Only boxes that you paused run again without that yes, as [their section](#the-boxes-that-you-paused) says.
- **Take the commands from the tool.** They are in the `fix` of each problem that `doctor --json` prints, and in the README of the installed version. They change between versions, so do not write them from memory.
- **Ask with choices**, in the tool for questions if you have one, or else as a numbered list in the chat. Put the choice you recommend first and say why. Ask only what you cannot find out, and put all of it into one round. Then wait. Silence or an unclear answer is a no.

## 1. See what is there

1. Find the bot. Its home is the nearest folder, from the current one upwards, that holds `bot.json`, and its ID is `bot:` followed by the `id` in that file. When there is none, say that `/dark-factory:setup` has to be typed in the chat of the bot that will be in charge, and stop.
2. Find the command: `dark-factory`, or `~/.dark-factory/bin/dark-factory`. When neither is there, install it as [the README](https://github.com/kousaku-maron/dark-factory/blob/main/apps/dark-factory/README.md) says. That puts the command in place and starts nothing.
3. Run `dark-factory doctor --json`. It changes nothing, and exits with 1 when it found a problem. When it prints no JSON because this version has no `doctor`, tell the user that `dark-factory update` is needed, and that a new version can also change how boxes that run now behave. Run it after their yes, or at once when there is no box. When the newest version has no `doctor` either, say so and stop: the setup needs a later release.
4. Read the README of the installed version: `https://raw.githubusercontent.com/kousaku-maron/dark-factory/v<version>/apps/dark-factory/README.md`, or with `main` when that tag does not exist. Read it whole. Read the README of a station, which it links to, once the station is chosen, or when you need it for a question.
5. Look for the box of this repository in the `config.yaml` of each box, and read which bots are in charge. Without a repository in the request, take the one whose box names this bot. Look at `status` for whether the box is paused.

When `doctor` finds no problem, and the box of this repository names this bot and is not paused, say so, with the last paragraph of this page, and stop. Ask nothing.

**When a box on this computer is not paused, starting the server or repairing something can start its work, and adding this repository to the settings of one of its stations can change the tickets and pull requests of this repository.** All boxes with the same station of the same bot share its settings. Before you do any of the three, tell the user which box that is and ask whether you may `pause` it. On a no, stop.

Write down the name of each box that you paused, also the one of this repository, and of no box that was paused before. [These boxes run again](#the-boxes-that-you-paused): the other ones however this setup ends, and the one of this repository when it ends before you ask at the end of step 4 whether to start. From then on, the answer decides about that one. Tell the user that when you ask whether you may pause them.

## 2. Ask what to use

Ask only what step 1 did not answer:

- Which repository. Offer those you find in the settings of this bot and in `gh repo list`.
- Which stations. A box that is there keeps the ones it has. Say in one line each what it does and what it writes outside, and recommend those that work on this repository already and, of the others, the ones that write the least. Use several questions when one does not hold them all.
- What the chosen stations cannot work without, such as where the tickets are, as their READMEs say. When a setting lets one chosen station use what another found, such as fixing what a verification found, offer that too. Use the default for everything else, and name those defaults in your summary.
- Where the reports go, when moody-blues or crazy-diamond is chosen and the `report_to` in its settings is missing or `none`. Offer nowhere (the default), on the pull request (only when every repository in those settings is private or internal), and a database in Notion that this setup makes. Say that the answer holds for every repository in those settings. For Notion, also ask for the URL of the page to put the database on. Step 3 makes it, after one more question. First run `show` of [the database section](#the-database-for-the-reports-in-notion) when these settings are there already: when it lists an `attempt`, or a config that names a database, offer that database first, and ask for no page. When the user does not want the one of an `attempt`, go on as [its section](#when-the-user-refuses-the-database-of-an-attempt) says.

When the box names another bot, show that and ask who is to be in charge.

## 3. Put in what is missing

1. When there is no box, add it with this bot. It gets every station, so take out of its new `config.yaml` the ones the user did not choose.
2. Run `doctor --json`, apply the `fix` of a problem, and run it again, until only problems of the table are left.

   | Problem | What to do instead of its `fix` |
   |---|---|
   | `automation_missing` | Run its `fix` with `--disabled` added |
   | `automation_off`, `old_automation_on` | Leave it for step 5 |
   | `server_never_ran`, `server_not_running`, `server_gave_up` | When no server ran before this setup, run `dark-factory serve` as a background task of this chat, until step 5 |
   | `server_old_version` | Have the server started again, as below |

   **A server that ran before this setup has to run after it too, however it ends. So never put a server of yours in its place**, also when a `fix` says to start it again, or when it stopped in the meantime. Once the boxes are paused as the end of step 1 says:

   - When a service runs it, restart that service as the README says.
   - When somebody started it by hand, ask the user to stop it and to run `dark-factory serve` again in a terminal of their own. On a no, leave it running, let [the boxes that you paused](#the-boxes-that-you-paused) run again, also the one of this repository, and stop this setup.

   Then wait until `doctor --json` finds neither that problem nor another one of the server. This server is not one that you started in step 3, so step 5 does not end it.

   When a `fix` needs a checkout of the repository, use the one that the scripts of this bot link to. When there is none, clone it to `~/dark-factory`. Ask the user to do what only they can, such as a login, and wait for it.
3. Write the settings of each station. In a file that was just made from an example, replace every example value or take it out. In a file that was there, add only what is missing for this repository.

   **Before you add this repository to the settings of a station, every box that shares them has to be paused**, as the end of step 1 says. When you paused one and a server runs, wait until `dark-factory status <that box>` shows that the station was read or asked after the pause, because a look that began earlier can still write.

   **When the station's own Automation is on and its settings lack this repository, adding it starts work at once.** Leave that for step 5, and say in step 4 that the list does not have the jobs of this station yet.
4. When the user chose Notion for the reports, make the database as the next section says.

### The database for the reports in Notion

`orca/lib/setup_report_database.py`, in the checkout that the scripts of this bot link to, makes the database with the right columns and writes the settings. When the file is not there, the checkout is too old: ask the user to pull it. Call Notion in no other way, and do not write `report_to` or `notion` yourself. Below, `CONFIG...` is `config/automations/<station>.yaml` in the home of its bot, for each of moody-blues and crazy-diamond whose reports go to Notion. Name both in one call, so that they share one database.

**Before `make` or `use` turns on the reports of a station, get a yes to who can read them**, for a new database and for one that is there. Say that **everybody who can see the database will be able to read the reports**, which say what is wrong in the code, and that everybody who can see a page can see a database made on it. Then wait for a yes. One yes in this setup is enough for the same page or database, also when you run a command again. On a no, run neither, and ask where the reports are to go instead. When the no is to the database of an `attempt`, go on as [its section](#when-the-user-refuses-the-database-of-an-attempt) says. A database that a config names stays there, and these commands take no other one in its place.

1. Run `python3 <checkout>/orca/lib/setup_report_database.py show --home <home of this bot> CONFIG...`. It lists the settings, the Notion connectors of Codex, and in `attempt` a database that an earlier setup did not finish.
   - Without a connector, ask the user to connect Notion in Codex, and wait. With several, ask which one.
   - When a config names a database, or `attempt` has a `data_source`, that one is used and none is made. Tell the user which one. Unless every config has `report_to: notion` and names both it and a connector already, ask the user to look at Share on that database in Notion, because `page` takes no database, and get the yes. For an `attempt`, `page_url` is the page it is on. Then go on with 3, without `--page`.
   - When `attempt` has no `data_source`, nobody knows whether Notion made the database. Go to 4.
2. Run `page --link <connector> --page <URL>`. Show the user the title of the page and who can see it: `audience` is who Notion says that is. When it is `null`, ask the user to look at Share on the page. Ask whether to make the database there, and get the yes.
3. Run `make --home <home of this bot> --link <connector> --page <URL> CONFIG...`.
4. When it ends with the error `unknown`, **do not run it again and do not make a database yourself**. Its message says what to look for in Notion. Ask the user to look. When the database is there, get the yes if this setup has none for its page yet. On a no, go on as [its section](#when-the-user-refuses-the-database-of-an-attempt) says. On a yes, run `use --home <home of this bot> --link <connector> --database <its URL> CONFIG...`. Only when the user says that it is not there, run `make` with `--not-in-notion`.
5. For any other error, put right what the message says and run the same command again. **Keep `--not-in-notion` when you ran it with that**, because the user has looked already. After a refused database, [its section](#when-the-user-refuses-the-database-of-an-attempt) says when to leave it out. Otherwise, leave it out only when a database may be there by now, because with it the command would make a second one. That is so when the message says to run `make` again without it, when the error is `busy` or `conflict`, which mean that something else was writing at the same time, and when the command ended without an answer. Without it, the command goes on with the database that was made. Once you have left it out, use it again only as 4 says, or when the user says that they deleted the database in Notion. Name the page with `--page` then.

When the user wants a database that they have already, ask them to look at Share on it in Notion, get the yes, and run `use` instead of 2 and 3. It looks at the columns. When they differ, it lists the differences and writes nothing. Show them to the user, and change nothing in that database. The user changes it, or you make a new one.

#### When the user refuses the database of an `attempt`

This is for a database that no config names. **Do not run `make` without `--not-in-notion` now**: while `attempt` has the `data_source` of that database, `make` ignores `--page` and writes the refused database into the settings. Do what fits the place that the user chose instead:

- **A new database on another page.** Do 2 for that page. After the yes, ask the user to delete the refused database in Notion, and wait until they say that they did. When they want to keep it, make no new one, and offer the other places. Note the `asked_at` of the `attempt`, and run `make --not-in-notion --home <home of this bot> --link <connector> --page <URL of the other page> CONFIG...`. When it ends with an error or without an answer, put right what the message says, and run `show` again. As long as `attempt` has the same `asked_at`, it is still the refused one: run the same command again, **with `--not-in-notion`**, also after an error for which 5 leaves it out. When the `asked_at` is another one or `attempt` is `null`, the refused one is forgotten: go on with 4 after the error `unknown`, and otherwise with 5, now without `--not-in-notion`.
- **A database that they have already.** Run `use` as above. It forgets the `attempt`, so nothing has to be deleted.
- **Nowhere, or the pull request.** Run neither `make` nor `use`.

## 4. Show the jobs while the box is paused

Wait until `dark-factory status <name>` shows an answer of every station that is newer than your last change, which takes a minute or more. A station that then cannot be read, or a job that says a station stopped, means that a setting is wrong or missing: correct it and look again. When a correction decides which tickets or pull requests are left out, ask first.

Then show the user:

- The jobs in the order the box would start them, with the station, what it would do, and the pull request or issue. When there is none, say so and why: a station that never ran before first only records the pull requests or tickets that are there, as its README says, and works on what comes after. What fails there now stays as it is.
- Everything you put in and wrote, with the defaults you chose.
- What a yes does, one line each: the server and how it will be kept running, each Automation that goes on, each old one that goes off by its name, and `resume`, also of the other boxes that you paused. An old one is on, belongs to a bot of this box, and starts one of its stations by itself. `doctor` names it only after `resume`, so find it in `orca automations list --json`. Say which other repositories it works on that have no box, because nobody works on them after it is off.

Ask whether to start. Offer to register the server with the service manager, to have the user run `dark-factory serve` in a terminal of their own, or to leave the box paused. When a server runs that you did not start, offer only to start or to leave the box paused.

## 5. Start it, or leave it paused

**On a yes**, in this order:

1. End the server you started in step 3. Register the service as the README says, or wait until the user has started theirs. Do not overwrite a service file that is there and differs: show the difference and ask.
2. Turn on the Automation that gets the jobs of each bot of the box.
3. Turn off the old Automations you named. When settings had to wait for this, write them now, show the new list, and ask again. On a no to that, take these settings out, turn the old Automations on again, leave the box paused, and let [the other boxes](#the-boxes-that-you-paused) run again.
4. Run `dark-factory resume <name>`, and then let [the other boxes](#the-boxes-that-you-paused) run again.
5. Run `doctor` until it finds no problem. A server that has just started needs up to a minute.

When a step fails and you cannot put it right, run `dark-factory pause <name>`, let [the other boxes](#the-boxes-that-you-paused) run again, wait as long as the README says for going back under "Switch a box over", and only then turn the old Automations you turned off on again. Say what failed.

**On a no**, let [the other boxes](#the-boxes-that-you-paused) run again, end the server you started in step 3 if it still runs, and change nothing else.

### The boxes that you paused

These are the boxes you wrote down in step 1. Once you have asked at the end of step 4 whether to start, leave the box of this repository out, because the answer decides about it. When no box is left, skip this.

1. Unless the box of this repository runs now, take this repository out of the settings that these boxes share. A station has one settings file in the home of its bot, for every box where that bot has that station. While this repository is in there, a box that runs again can start work on it. Take out only what this setup added for this repository, and leave the files that no box you paused uses.
2. When the box of this repository is one of these boxes, nobody has said yes to what this setup changed for it. So also put back the rest of that: the values you changed for this repository in those files, and the stations and the bot in the `config.yaml` of the box. When you took out or put back anything, wait until `dark-factory status <name>` shows that each station was read or asked after that, because a box that runs again also starts jobs from the last answer. When no server runs, wait instead until that answer no longer counts, as the README says under "How often and how long".
3. Unless the box of this repository runs now, end the server you started in step 3.
4. Run `dark-factory resume <name>` for each of these boxes.
5. Look at each with `dark-factory status <name>`. When one is still paused, tell the user its name, that it starts no work until then, and the command that starts it: `dark-factory resume <name>`. When no server runs, say that they start no work until one does.

## 6. Say how it ended

Say what runs now, or that the box is paused and none of its work starts. Name the boxes that run again, and the settings you took out for them, which the next setup adds again. Say how to go on: type `/dark-factory:setup` again to start a box that is paused, `dark-factory pause <name>` to stop one that runs, and `dark-factory status` to look.
