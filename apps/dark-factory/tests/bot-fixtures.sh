# shellcheck shell=bash
# The homes of made-up bots for test-dark-factory.sh, which sources this file with HOME in its sandbox.

BOTS="$HOME/.orca/bots"
BOT_HOME="$BOTS/tidy"
STATES="$BOT_HOME/state"
MINE="OWNER/my-app"

# bot:abc is in charge of all four stations and has no work yet.
make_bot() {
  local station
  mkdir -p "$BOTS/broken" "$HOME/homes/tidy/config/automations" "$HOME/homes/tidy/state" "$HOME/elsewhere/harvest"
  echo '{"id": ' >"$BOTS/broken/bot.json"
  echo '{"schemaVersion": 1, "id": "abc"}' >"$HOME/homes/tidy/bot.json"
  ln -s "$HOME/homes/tidy" "$BOT_HOME"
  for station in aerosmith moody-blues crazy-diamond; do mkdir "$STATES/$station"; done
  echo 'repository: "OWNER/my-app"  # its only one' >"$BOT_HOME/config/automations/aerosmith.yaml"
  printf 'repositories:\n  - OWNER/my-app\n' >"$BOT_HOME/config/automations/moody-blues.yaml"
  printf 'repositories:\n  - OWNER/my-app\nstate_dir: "state/crazy-diamond"\n' >"$BOT_HOME/config/automations/crazy-diamond.yaml"
  printf 'repositories:\n  OWNER/my-app:\n    prs: ""\n  OWNER/other:\n    prs: ""\nstate_dir: "%s"\n' "$HOME/elsewhere/harvest" \
    >"$BOT_HOME/config/automations/harvest.yaml"
  echo '{"tickets": {}, "tasks": {}, "bundles": {}, "questions": {}, "targets": {}}' >"$STATES/aerosmith/state.json"
  echo '{"prs": {}}' | tee "$STATES/moody-blues/heads.json" "$STATES/crazy-diamond/heads.json" >"$STATES/crazy-diamond/outlook.json"
  echo '{}' | tee "$STATES/moody-blues/workers.json" >"$STATES/crazy-diamond/workers.json"
  echo '{"saved_at": "2026-01-01T12:00:00+00:00", "drifts": {}}' >"$HOME/elsewhere/harvest/seen.json"
  echo '{"hooks": {}, "outdated": {}, "writes": {}}' >"$HOME/elsewhere/harvest/observed.json"
}

give_the_bot_work() {
  cat >"$STATES/aerosmith/state.json" <<'JSON'
{"tickets": {"t1": {"active": true, "title": "x"}},
 "tasks": {
  "owner/my-app#5": {"ticket": "t1", "kind": "issue", "state": "bundled", "bundle": "b1", "added_at": "2026-01-01T09:00:00+00:00", "goal": null, "goal_question": null},
  "owner/my-app#6": {"ticket": "t1", "kind": "issue", "state": "bundled", "bundle": "b2", "added_at": "2026-01-01T09:00:00+00:00", "goal": null, "goal_question": null},
  "owner/my-app#7": {"ticket": "t1", "kind": "issue", "state": "merged", "bundle": "b2", "added_at": "2026-01-01T09:00:00+00:00", "goal": null, "goal_question": null}},
 "bundles": {
  "b1": {"state": "running", "queued_at": "2026-01-01T10:00:00+00:00", "started_at": "2026-01-01T11:00:00+00:00"},
  "b2": {"state": "queued", "queued_at": "2026-01-01T10:00:00+00:00"}},
 "questions": {}, "targets": {}}
JSON
  cat >"$STATES/moody-blues/heads.json" <<'JSON'
{"prs": {
 "OWNER/my-app#41": {"head_sha": "aaa", "seen_at": "2026-01-01T09:00:00+00:00", "waiting": "it is being verified", "moves": null},
 "OWNER/my-app#42": {"head_sha": "bbb", "seen_at": "2026-01-01T09:00:00+00:00", "waiting": "its checks still run", "moves": null},
 "OWNER/other#43": {"head_sha": "ccc", "seen_at": "2026-01-01T09:00:00+00:00", "waiting": "its checks still run", "moves": null}}}
JSON
  cat >"$STATES/moody-blues/workers.json" <<'JSON'
{"OWNER/my-app#41": {"state": "running", "head_sha": "aaa", "started_at": "2026-01-01T09:00:00+00:00"}}
JSON
  cat >"$STATES/crazy-diamond/heads.json" <<'JSON'
{"prs": {
 "OWNER/my-app#41": {"head_sha": "aaa", "head_ref": "topic/a", "due": null, "held_change": false},
 "OWNER/my-app#42": {"head_sha": "bbb", "head_ref": "topic/b", "due": null, "held_change": false},
 "OWNER/my-app#44": {"head_sha": "ddd", "head_ref": "topic/d", "due": null, "held_change": false}}}
JSON
  cat >"$STATES/crazy-diamond/workers.json" <<'JSON'
{"OWNER/my-app#41": {"state": "running", "events": [{"action": "fix"}], "head_ref": "topic/a", "queued_at": "2026-01-01T09:00:00+00:00", "started_at": "2026-01-01T09:30:00+00:00"},
 "OWNER/my-app#42": {"state": "queued", "events": [{"action": "fix"}], "head_ref": "topic/b", "queued_at": "2026-01-01T09:00:00+00:00"}}
JSON
  cat >"$STATES/crazy-diamond/outlook.json" <<'JSON'
{"prs": {"OWNER/my-app#41": {"work": "a worker runs on it"}, "OWNER/my-app#42": {"work": "it is queued for a worker"}, "OWNER/my-app#44": {"work": null}}}
JSON
  cat >"$STATES/crazy-diamond/verifier-questions.jsonl" <<'JSON'
{"type": "asked", "id": "Q1", "repo": "OWNER/my-app", "pr_number": 44, "recorded_at": "2026-01-01T09:00:00+00:00", "examples": [{"findings": []}, {"findings": ["0123456789abcdef"]}]}
JSON
  cat >"$HOME/elsewhere/harvest/seen.json" <<JSON
{"saved_at": "2026-01-01T12:00:00+00:00", "drifts": {
 "issue_left_open:OWNER/my-app#8": {"occurrence": "o1", "action": "notify", "subject": "https://github.com/$MINE/issues/8"},
 "issue_left_open:OWNER/my-app#9": {"occurrence": "o2", "action": "notify", "subject": "https://github.com/$MINE/issues/9"},
 "issue_missing:t1": {"occurrence": "o3", "action": "notify", "subject": "https://notes.example/t1"}}}
JSON
  cat >"$HOME/elsewhere/harvest/decisions.json" <<JSON
{"hooks": {"h1": {"hook": "close-it", "drift": "issue_left_open:OWNER/my-app#8", "occurrence": "o1", "subject": "https://github.com/$MINE/issues/8", "at": "2026-01-01T09:00:00+00:00", "started_at": "2026-01-01T09:10:00+00:00"}}}
JSON
}

bot_files() {
  ls -lAR "$BOTS" "$HOME/homes" "$HOME/elsewhere"
  find "$BOTS" "$HOME/homes" "$HOME/elsewhere" -type f -exec cksum {} +
}
