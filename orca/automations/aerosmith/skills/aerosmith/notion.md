# What to do on Notion

SKILL.md sends you here. `S` and the folder you run commands in are as it says.

```bash
python3 S/notion_codex_adapter.py --home . fetch   <<<'{"id": "<page>"}'
python3 S/notion_codex_adapter.py --home . history <<<'{"id": "<page>"}'
python3 S/notion_codex_adapter.py --home . append  <<<'{"id": "<page>", "bundle": "<bundle>", "run": <run>, "heading": "<heading>", "text": "<body>", "files": ["<image or video path>"]}'
```

## Stops

Put each on the stop's item, as step 1 of "0. Check why you woke" says.

- `16` (the data source has no last edited time property): ask the owner to add a "Last edited time" property to the ticket database. It may stay hidden in every view. Say that the bot does nothing until it is added and starts on its own once it is (`--option` that it was added, `--option` to wait). `ack-stop` records that you asked; the precheck clears the record when the property is there.
- `14` (no baseline yet): do not run `--baseline` yourself. Deciding not to process the tickets there now is the owner's call: the stop's item asks whether to record the baseline (`--option` to record it, `--option` to wait). Run `python3 S/precheck.py --home . --baseline` only after the owner answers to record it.

## Read a ticket

Read the body (`fetch`) and the change history (`history`).

## Append a result

For each ticket of the bundle (`tickets` in the output of `state.py take-handed`), append the work once to the end of its body (`append` with the bundle id in `bundle` and the `run` of the worker's spec in `run`), naming only that ticket's tasks. When it is refused because the bundle has no running worker or is at another run, append nothing and go on with step 3 of "7. When a worker reports". Give it one heading (`heading`), and under it (`text`) list the bundle's tasks in the PR (each issue's URL, or "the ticket body"), what was happening, how it was fixed, and the PR URL. If a task did not reproduce, say so and say what was tried. Name no other GitHub issue. Pass the before-and-after images and videos the worker saved as paths in `files`. The adapter uploads them to Notion and places them under the heading. Pass nothing but images and videos (the adapter refuses anything else). Refer to other pages with links, not tags such as `<page>` (the adapter refuses tags). Do not pass a file over 20 MiB; put a link to the image attached to the PR in `text` instead.

Write in Japanese, as the owner, with no bot-style preamble. Do not change the original body. The adapter writes only to a ticket whose bundle has a running worker, and once per run of that bundle.
