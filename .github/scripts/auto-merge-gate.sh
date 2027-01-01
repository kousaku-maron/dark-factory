#!/usr/bin/env bash
set -euo pipefail

# Turns GitHub's Auto-merge on or off for pull request $PR_NUMBER of $REPO on
# every pull request event, for .github/workflows/auto-merge.yml. GitHub then
# merges once the checks the main ruleset requires pass.
#
# On (with the auto-merge label) for:
# - Dependabot's npm updates, and its patch and minor updates of actions
#   (ECOSYSTEM and UPDATE_TYPE, from dependabot/fetch-metadata; empty when it
#   could not verify the update), that touch no file of HELD's deploy group. A
#   major update also needs main's rules to require the status MARK, which says
#   that the update was verified.
#   When the owner, or a worker as the owner, pushed to such a pull request, it
#   may touch no file HELD lists at all.
# - The owner's changes that touch no file HELD lists, at any size, while main's
#   rules require the status MARK. Without it nothing but CI has looked at them.
# Both must come from a branch of $REPO, target main, be ready for review, and
# lack the no-auto-merge label. Any other pull request has Auto-merge turned off
# (and the label removed), so a later push that adds a held file stops it.
#
# Without a required check in main's rules, --auto would merge at once, so then
# the script turns nothing on.
#
#   REPO=o/r PR_NUMBER=7 HEAD_SHA=<sha> OWNER=o [ECOSYSTEM=... UPDATE_TYPE=...] .github/scripts/auto-merge-gate.sh

: "${REPO:?}" "${PR_NUMBER:?}" "${HEAD_SHA:?}" "${OWNER:?}"
UPDATE_TYPE="${UPDATE_TYPE:-}"
ECOSYSTEM="${ECOSYSTEM:-}"
LABEL="auto-merge"
MARK="crazy-diamond"
DEPENDABOT="dependabot[bot]"

# HELD: the files whose change waits for the owner's approval, one
# "<group><tab><case pattern>" line each; the first pattern a path matches
# decides, and the group "pass" holds nothing. dev/test-auto-merge.sh checks
# that every pattern still matches a file of the repository.
#
# Any other change merges once CI passes and the status MARK, which main's rules
# require, says that its verification and fixes are done. A problem found later
# gets an issue and a fix. So this list has only what that cannot make good:
# - hook: install.sh links the framework into ~/.config and wires its hooks
#   into every wrapper, so everything under apps/pstack-out-of-tree/ runs
#   for every agent on the machine once merged, except Markdown and tests.
# - mark: the code that turns what a bot knows about a pull request into the
#   state of its commit status, and that writes it to GitHub. A mistake there
#   could let every later pull request merge unverified. Also the code that
#   decides whose pull requests a worker takes, and so whose code runs on the
#   owner's computer, and the code that decides whose issues it takes, and so
#   whose words it follows. Also the code of sticky-fingers that reads the owner's
#   answer, checks that a pull request may be merged, and merges it. A mistake
#   there could merge what the owner never allowed. The files that only supply
#   the facts are not listed.
# - leak: the code that decides whether a report about a pull request may reach
#   GitHub. A report says how to reproduce each finding, and what a public
#   repository has shown cannot be taken back. The code that writes the reports
#   to Notion is not listed.
# - deploy: a merge to main deploys the relay (deploy-bot-network.yml), so what
#   ends up on Cloudflare is decided by the merge. This group holds Dependabot's
#   updates too. The workflow is in it because it runs with the Cloudflare
#   token. Nothing else outside apps/bot-network/ reaches the deployed
#   code: the workflow and deploy.ts name the lockfile's folder and the config,
#   so no package.json or wrangler.json in a parent folder takes their place.
#   The pass lines are the files that neither the deployed code nor the deploy
#   reads. NOT_DEPLOYED in deploy.ts is the same list. A new file is held, since
#   one such as .npmrc or .env changes a deploy by being there.
# - release: a merge to main releases dark-factory when it changes this file
#   (release-dark-factory.yml). No other file of it releases anything.
# - github: the gate itself, CI, and the ruleset.
HELD="
pass	apps/pstack-out-of-tree/tests/*
pass	apps/pstack-out-of-tree/*.md
hook	apps/pstack-out-of-tree/*
mark	orca/lib/commit_status.py
mark	orca/lib/pr_authors.py
mark	orca/automations/aerosmith/scripts/issue_trust.py
mark	orca/automations/crazy-diamond/scripts/pr_statuses.py
mark	orca/automations/moody-blues/scripts/pr_statuses.py
mark	orca/automations/sticky-fingers/scripts/actions.py
mark	orca/automations/sticky-fingers/scripts/github.py
mark	orca/automations/sticky-fingers/scripts/merge_question.py
mark	orca/automations/sticky-fingers/scripts/readiness.py
leak	orca/lib/pr_artifact.py
leak	orca/lib/repo_visibility.py
leak	orca/lib/report_to.py
pass	apps/bot-network/tests/*
pass	apps/bot-network/assets/*
pass	apps/bot-network/*.md
pass	apps/bot-network/scripts/bots.ts
pass	apps/bot-network/scripts/printable.ts
pass	apps/bot-network/scripts/webhook-input.ts
pass	apps/bot-network/tsconfig.node.json
deploy	apps/bot-network/*
deploy	.github/workflows/deploy-bot-network.yml
release	apps/dark-factory/VERSION
github	.github/*
"

held_groups=()
held_patterns=()
while IFS="$(printf '\t')" read -r g p; do
  [ -z "$p" ] || { held_groups+=("$g"); held_patterns+=("$p"); }
done <<EOT
$HELD
EOT

# held_group <path>: sets group to the HELD group of <path>, or to nothing.
held_group() {
  local i
  group=""
  for i in "${!held_patterns[@]}"; do
    # shellcheck disable=SC2254 # the pattern is a glob on purpose
    case "$1" in
      ${held_patterns[$i]})
        [ "${held_groups[$i]}" = pass ] || group="${held_groups[$i]}"
        return
        ;;
    esac
  done
}

# held_files_reason [<group>]: why the changed files keep Auto-merge off, or
# nothing. With <group>, only that group's files do.
# A rename counts both its old and its new path. The file list stops at 3000
# files, so its length is checked against the pull request's own count.
held_files_reason() {
  local only="${1:-}" list listed=0 held="" status path previous p group
  list=$(gh api --paginate "repos/$REPO/pulls/$PR_NUMBER/files?per_page=100" --jq '.[] | [.status, .filename, .previous_filename // ""] | @tsv') \
    || { echo "GitHub did not list the files."; return; }
  while IFS="$(printf '\t')" read -r status path previous; do
    [ -n "$path" ] || continue
    listed=$((listed + 1))
    for p in "$path" "$previous"; do
      [ -n "$p" ] || continue
      held_group "$p"
      [ -z "$group" ] || [ "$group" != "${only:-$group}" ] || held="$held$group: $status $p"$'\n'
    done
  done <<EOT
$list
EOT
  if [ "$listed" -eq 0 ] || [ "$listed" -ne "$changed_files" ]; then
    echo "GitHub listed $listed of $changed_files changed files."
  elif [ -n "$held" ]; then
    printf 'These files wait for the owner'"'"'s approval:\n%s' "$held"
  fi
}

# mark_required: whether main's rules require the status MARK.
mark_required() { grep -qxF "$MARK" <<< "$required"; }

# dependabot_reason: why Dependabot's pull request keeps Auto-merge off, or
# nothing. These reason functions run inside $(), where set -e is off, so a
# failed call must give a reason itself.
#
# Whoever pushes a commit writes its author, so an author proves nothing. GitHub
# keeps who pushed to the branch, and lets only people and apps with write access
# to this repository do it, never a fork. So every push must be Dependabot's or
# the owner's, and the one of this head must be among them.
dependabot_reason() {
  local pushes list listed others strangers
  case "$ECOSYSTEM/$UPDATE_TYPE" in
    npm_and_yarn/version-update:semver-major)
      if ! mark_required; then
        echo "A major update waits for a person until main's rules require the status $MARK."
        return
      fi
      ;;
    npm_and_yarn/version-update:semver-minor | npm_and_yarn/version-update:semver-patch) ;;
    github_actions/version-update:semver-minor | github_actions/version-update:semver-patch) ;;
    *)
      echo "Dependabot update '$ECOSYSTEM/$UPDATE_TYPE' is not a verified npm update, or patch or minor update of an action."
      return
      ;;
  esac

  pushes=$(gh api --paginate --method GET "repos/$REPO/activity" -f ref="refs/heads/$head_ref" -F per_page=100 \
    --jq '.[] | [.after, .actor.login // "-"] | @tsv') \
    || { echo "GitHub did not list the pushes."; return; }
  if ! grep -q "^$HEAD_SHA$(printf '\t')" <<< "$pushes"; then
    echo "GitHub does not say who pushed $HEAD_SHA."
    return
  fi
  others=$(cut -f2 <<< "$pushes" | grep -vxF -e "$DEPENDABOT" -e "$OWNER" | sort -u || true)
  if [ -n "$others" ]; then
    printf 'Someone other than Dependabot and the owner pushed to it:\n%s\n' "$others"
    return
  fi

  # dependabot/fetch-metadata verifies only the first commit. The list may stop
  # early, so its length is checked against the pull request's own count.
  list=$(gh api --paginate "repos/$REPO/pulls/$PR_NUMBER/commits?per_page=100" \
    --jq '.[] | [.sha, .author.login // "-", (.author.login == "'"$DEPENDABOT"'" and .commit.verification.verified == true)] | @tsv') \
    || { echo "GitHub did not list the commits."; return; }
  listed=$(grep -c . <<< "$list" || true)
  if [ "$listed" != "$commits" ]; then
    echo "GitHub listed $listed of $commits commits."
    return
  fi
  if ! others=$(awk -F'\t' '$3 != "true"' <<< "$list") \
    || ! strangers=$(awk -F'\t' -v owner="$OWNER" '$3 != "true" && ($2 "") != owner { print $1 "\t" $2 }' <<< "$list"); then
    echo "The authors of the commits could not be read."
    return
  fi
  if [ -n "$strangers" ]; then
    printf "These commits are neither verified Dependabot commits nor the owner's:\n%s\n" "$strangers"
  elif [ -z "$others" ]; then
    held_files_reason deploy
  else
    held_files_reason
  fi
}

# A failed call stops the script here (set -e), before anything changes.
pr=$(gh api "repos/$REPO/pulls/$PR_NUMBER" --jq '[
  .head.sha, .head.ref, .user.login, .head.repo.full_name, .base.ref, .draft,
  any(.labels[]; .name == "no-auto-merge"), any(.labels[]; .name == "'"$LABEL"'"),
  .auto_merge != null, .changed_files, .commits
] | @tsv')
IFS="$(printf '\t')" read -r head_sha head_ref author head_repo base draft opted_out labeled auto changed_files commits <<EOT
$pr
EOT
required=$(gh api "repos/$REPO/rules/branches/main" \
  --jq '.[] | select(.type == "required_status_checks") | .parameters.required_status_checks[].context')

# The file list belongs to the head GitHub shows now, so a newer head turns
# Auto-merge off until the run for that push decides again.
if [ "$head_sha" != "$HEAD_SHA" ]; then
  reason="The head moved from $HEAD_SHA to $head_sha after this event."
elif [ "$head_repo" != "$REPO" ]; then
  reason="It comes from $head_repo, not a branch of $REPO."
elif [ "$base" != main ]; then
  reason="It targets $base, not main."
elif [ "$draft" = true ]; then
  reason="It is a draft."
elif [ "$opted_out" = true ]; then
  reason="It has the no-auto-merge label."
elif [ "$author" = "$DEPENDABOT" ]; then
  reason=$(dependabot_reason)
elif [ "$author" = "$OWNER" ] && ! mark_required; then
  reason="The owner's changes wait for the owner until main's rules require the status $MARK."
elif [ "$author" = "$OWNER" ]; then
  reason=$(held_files_reason)
else
  reason="$author is neither the owner nor Dependabot."
fi

if [ -n "$reason" ]; then
  printf '::notice::Auto-merge stays off. %s\n' "$reason"
  if [ "$auto" = true ]; then
    gh pr merge "$PR_NUMBER" --repo "$REPO" --disable-auto
  fi
  if [ "$labeled" = true ]; then
    gh api --method DELETE "repos/$REPO/issues/$PR_NUMBER/labels/$LABEL" --silent
  fi
  exit 0
fi

if [ -z "$required" ]; then
  echo "::warning::Auto-merge not turned on. No ruleset requires a status check on main, so GitHub would merge at once."
  exit 0
fi

# --match-head-commit refuses when a newer commit arrived after this event; the
# run for that push decides again.
gh pr merge "$PR_NUMBER" --repo "$REPO" --auto --merge --match-head-commit "$HEAD_SHA"
gh api --method POST "repos/$REPO/issues/$PR_NUMBER/labels" -f "labels[]=$LABEL" --silent
echo "::notice::Auto-merge is on. GitHub merges once main's required checks pass."
