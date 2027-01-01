# Finds the tests that changed files need, for dev/select-tests.sh.
#
# Reads the changed paths, a blank line, then repo_files. Prints
# "<prefix><TAB><reason>" lines: run the entry points whose path starts with
# <prefix>, or every one for the prefix "all". For an entry point several lines
# match, the first one's reason is the closest.
#
# It places the files under orca/, dev/, and .github/, and every README with its
# pictures. A bot, a plugin of Orca, a package in orca/lib/,
# dev/automation-template/, and dev/station-template/ are one unit each, and any
# other file is a unit of its own (unit_of). A change needs the tests of its unit
# (tests_of) and of every unit that uses it, directly or through others. A file
# uses:
#
# - the units it names as a word, in code, a path, or a shell call (add_names,
#   may_name). A bot's name alone may be a message or a label, so it counts only
#   in a unit that also has a path to other bots than its own (goes_to_bots). The
#   name or the path may be in what the unit uses (use_mentioned).
# - in a test in dev/, only what "$ROOT/<path>" and "$SCRIPT_DIR/<path>" name.
# - every unit of orca/, when it is there and builds a module name at run time
#   (COMPUTED), or is a test of orca/lib/tests/ or orca/automations/tests/ and
#   lists the bots (LISTS).
# - every file, when it is a test in dev/ and reads "$ROOT/$name".
#
# Comment lines count for nothing, and so do the names in Markdown, workflows, and
# pictures: a test reads those as text and does not run what they name.
#
# Where a file reads what this cannot tell, or not what this tells, it says so
# in a comment "test-reads: <path>...", or "test-reads: nothing". A path may end
# in "/" for a folder, and has "*" for any name and "<bot>" for the folder of any
# bot. The comment stands for the line it ends, or, on a line of its own, for the
# line below it. Several in a row all stand for the line below them. A path that
# no file has uses everything. Two more go on a line of their own:
# "test-reads-only: <path>..." stands for the whole file, and
# "test-skips: <path>..." in a test of orca/automations/tests/ says that a
# change to these files alone does not need it, though it uses them.
#
# A change that reaches no test runs every one, or every one under orca/ for a
# file there. So does a deleted file, unless it is of a bot or a plugin. Only a
# README may reach none. A test that a change reaches only through a file that
# uses everything does not count here: every change reaches that test, so it does
# not show that something knows this file.
#
# Runs under gawk, mawk, busybox awk, and BSD awk.

# is_doc <path>: a README or a picture in one. People read them, and only the
# tests that name one do. The README of the template goes into every Automation.
function is_doc(path) {
  if (path ~ /^dev\/automation-template\//) return 0
  return path ~ /(^|\/)README(\.ja)?\.md$/ || path ~ /^(orca|apps)\/(.+\/)?assets\/[^\/]+\.(svg|png|webp|jpe?g|gif)$/
}

# is_settings <path>: the settings of a bot, which orca/lib/automation_settings.py
# loads. No test of the bot does, so they are not part of the bot.
function is_settings(path) { return path ~ /^orca\/automations\/[^\/]+\/settings\.py$/ }

function is_test(path) { return path ~ /\/tests\// || path ~ /^dev\/test-[^\/]+\.sh$/ }

function is_entry(path) { return path == "dev/check-repo.sh" || is_test(path) && path ~ /\/test-[^\/]+\.sh$/ }

# is_tool <path>: a file that only tests and other tools use.
function is_tool(path) { return path ~ /^(dev|\.github)\// }

function unit_of(path,    part, n) {
  if (match(path, /^dev\/(automation|station)-template\//)) return substr(path, 1, RLENGTH - 1)
  if (is_doc(path) || is_tool(path) || is_settings(path) || path ~ /^orca\/(lib|automations)\/tests\//) return path
  n = split(path, part, "/")
  if (part[1] != "orca") return is_test(path) ? path : ""
  if (part[2] == "lib" && n == 3 && part[3] ~ /\.py$/) return "orca/lib/" stem(part[3])
  if (part[2] ~ /^(lib|automations|plugins)$/ && n > 3) return "orca/" part[2] "/" part[3]
  return ""
}

function base(path) {
  sub(/.*\//, "", path)
  return path
}

function stem(path) {
  path = base(path)
  sub(/\.[^.]*$/, "", path)
  return path
}

# tests_of <unit>: the entry points that run the unit itself, if any.
function tests_of(unit) {
  if (is_entry(unit)) return unit
  if (is_doc(unit)) return ""
  if (unit ~ /^orca\/lib\//) return "orca/lib/tests/"
  if (unit ~ /^orca\/(automations|plugins)\/[^\/]+$/) return unit "/"
  if (unit ~ /^(apps|plugins)\//) return substr(unit, 1, index(unit, "/tests/") + 6)
  return ""
}

# add_names <path> <unit>: the names other files have for the unit.
function add_names(path, unit,    part, n) {
  if (path ~ /^(apps|plugins)\/.*\/tests\// || is_settings(path)) return
  n = split(path, part, "/")
  if (is_doc(path)) {
    if (n > 1) add_name(part[n - 1] "/" part[n], unit)
  } else add_name(unit == path && path ~ /^orca\/.*\.py$/ ? stem(path) : base(unit), unit)
}

function add_name(name, unit) {
  if ((name, unit) in named) return
  named[name, unit] = 1
  name_text[++names] = name
  name_unit[names] = unit
}

# may_name <path> <unit>: whether the file uses the unit when it has its name.
function may_name(path, unit) {
  if (path ~ /^dev\/test-/) return 0
  if (is_doc(unit) || is_entry(unit)) return is_test(path)
  if (is_tool(unit)) return is_tool(path) || is_test(path)
  return path ~ /^orca\//
}

# has_word <text> <name>. A file name is not a word of a longer one:
# test-run-all.sh does not name run-all.sh.
function has_word(text, name,    at, more) {
  more = name ~ /\./ ? "[A-Za-z0-9_-]" : "[A-Za-z0-9_]"
  text = " " text " "
  while ((at = index(text, name)) > 0) {
    if (at > 1 && substr(text, at - 1, 1) !~ more && substr(text, at + length(name), 1) !~ /[A-Za-z0-9_]/) return 1
    text = substr(text, at + 1)
  }
  return 0
}

# matches <path> <pattern>: a pattern is a path of a test-reads: comment.
function matches(path, pattern) {
  gsub(/[.]/, "[.]", pattern)
  gsub(/[*]/, "[^/]*", pattern)
  if (pattern ~ /<bot>/) {
    if (path ~ /^orca\/automations\/tests\//) return 0
    gsub(/<bot>/, "[^/]+", pattern)
  }
  return path ~ ("^" pattern (pattern ~ /\/$/ ? "" : "$"))
}

# add_read <path> <pattern>: the file reads what the pattern matches.
function add_read(path, pattern,    i, unit, found) {
  read_path[++reads] = path
  read_pattern[reads] = pattern
  for (i = 1; i <= file_count; i++) {
    if (!matches(files[i], pattern)) continue
    found = 1
    unit = unit_of(files[i])
    # One file of a bot is not the bot, so only a change to that file counts (reach_readers).
    if (unit != "" && (index(files[i], unit "/") != 1 || matches(unit "/", pattern))) add_use(unit_of(path), unit, path " reads " pattern)
  }
  if (!found) computes[unit_of(path)] = path " names " pattern ", which no file has"
}

function add_use(unit, used, reason) {
  if (unit == used || (unit, used) in uses) return
  uses[unit, used] = reason
  use_unit[++use_count] = unit
  use_used[use_count] = used
}

# noted <path> <text>: records the test-reads: and test-skips: comments of a file
# and returns the text without the lines they stand for.
function noted(path, text,    line, n, i, rest, only, own, above) {
  if (text !~ /test-(reads|reads-only|skips):/) return text
  only = text ~ /\n[ \t]*(#|\/\/) test-reads-only:/
  n = split(text, line, "\n")
  for (i = 1; i <= n; i++) {
    own = match(line[i], /^[ \t]*(#|\/\/) test-(reads|reads-only|skips):/)
    if (own && line[i] ~ /test-skips:|test-reads-only:/ || !only && match(line[i], /(#|\/\/) test-reads:/)) {
      note(path, line[i] ~ /test-skips:/, substr(line[i], RSTART + RLENGTH))
      above = own && (above || line[i] ~ /test-reads:/)
    } else if (above) above = 0
    else rest = rest "\n" line[i]
  }
  return only ? "" : rest
}

# note <path> <skip> <words>: records the paths of one comment.
function note(path, skip, words,    word, n, i) {
  n = split(words, word, " ")
  for (i = 1; i <= n; i++) {
    if (skip) skips[path] = skips[path] " " word[i]
    else if (word[i] != "nothing") add_read(path, word[i])
  }
}

# scan_root <path> <text>: records what a test in dev/ reads of the repository.
function scan_root(path, text,    at, name) {
  while (match(text, /[$][{]?(REPO_)?(ROOT|SCRIPT_DIR)[}]?"?\/"?[A-Za-z0-9_.*\/$-]*/)) {
    name = substr(text, RSTART, RLENGTH)
    text = substr(text, RSTART + RLENGTH)
    at = name ~ /SCRIPT_DIR/ ? "dev/" : ""
    sub(/^[^\/]*\/"?/, "", name)
    if (name ~ /^\.\./) continue
    if (name == "" || name ~ /[$]/) {
      computes[path] = path " computes a path"
      continue
    }
    name = at name
    if (!(name in exists) && !matches_file(name)) name = name "/"
    add_read(path, name)
  }
}

function matches_file(pattern,    i) {
  for (i = 1; i <= file_count; i++) if (matches(files[i], pattern)) return 1
  return 0
}

# computed <text>: whether a line builds a module name. An import alone, and the
# call that takes the spec another one made, do not.
function computed(text) {
  gsub(/\n/, "\n\n", text)
  gsub(/\n[ \t]*import (importlib\.util|importlib|runpy|pkgutil)[ \t]*\n/, "\n\n", text)
  gsub(/importlib\.util\.module_from_spec/, "", text)
  return text ~ COMPUTED
}

# goes_to_bots <path> <text>: whether the file has a path to another bot than its
# own. Every test in orca/automations/tests/ does. config/automations/ in the
# home of a bot holds settings, not bots.
function goes_to_bots(path, text,    others, i) {
  if (path ~ /^orca\/automations\/tests\//) return 1
  gsub("config" SEP "automations", ".", text)
  others = "\001" # in no file; mawk refuses an empty group
  for (i = 1; i <= bots; i++) {
    if (index(path, bot[i] "/") == 1) gsub("automations" SEP base(bot[i]) NOT_NAME, ".", text)
    else others = others "|" base(bot[i])
  }
  others = "(" others ")"
  return text ~ TO_BOTS || text ~ ("[.][.]" SEP others NOT_NAME) || text ~ (NOT_NAME others SEP "(scripts|tests|skills)")
}

# use_mentioned: a unit uses the bots it mentions when it opens their folder. What
# it uses counts for both, so one file may have the name and another the path.
function use_mentioned(    i, b, user, used, again) {
  do {
    again = 0
    for (i = 1; i <= use_count; i++) {
      user = use_unit[i]
      used = use_used[i]
      if (used in opens && !(user in opens)) again = opens[user] = 1
      for (b = 1; b <= bots; b++) {
        if (user == bot[b] || !((used, bot[b]) in mentions) || (user, bot[b]) in mentions) continue
        mentions[user, bot[b]] = uses[user, used] "; " mentions[used, bot[b]]
        again = 1
      }
    }
    for (i = 1; i <= unit_count; i++) {
      user = units[i]
      if (!(user in opens)) continue
      for (b = 1; b <= bots; b++) {
        if (!((user, bot[b]) in mentions) || (user, bot[b]) in uses) continue
        add_use(user, bot[b], mentions[user, bot[b]])
        again = 1
      }
    }
  } while (again)
}

# scan <path>: records the units the file uses.
function scan(path,    unit, text, got, i) {
  unit = unit_of(path)
  while ((got = (getline text < path)) > 0) {
    text = noted(path, "\n" text)
    gsub(/\n[ \t]*(#|\/\/)[^\n]*/, "", text)
    if (path ~ /^dev\/test-/) scan_root(path, text)
    if (path ~ /^orca\// && !(unit in computes) && computed(text)) computes[unit] = path " computes a module name"
    if (path ~ /^orca\/(lib|automations)\/tests\// && !(unit in computes) && text ~ LISTS) computes[unit] = path " lists the bots"
    if (path ~ /^orca\// && !(unit in opens) && goes_to_bots(path, text)) opens[unit] = 1
    for (i = 1; i <= names; i++) {
      if (name_unit[i] == unit || (unit, name_unit[i]) in uses || (unit, name_unit[i]) in mentions || !may_name(path, name_unit[i])) continue
      if (!has_word(text, name_text[i])) continue
      if (name_unit[i] ~ BOT) mentions[unit, name_unit[i]] = path " names " name_text[i]
      else add_use(unit, name_unit[i], path " names " name_text[i])
    }
  }
  if (got < 0) {
    print "test-users: cannot read " path > "/dev/stderr"
    exit 1
  }
  close(path)
}

# skipped <unit> <path>: whether the unit is a test that a change to the path
# does not need.
function skipped(unit, path,    pattern, n, i) {
  if (!(unit in skips)) return 0
  n = split(skips[unit], pattern, " ")
  for (i = 1; i <= n; i++) if (matches(path, pattern[i])) return 1
  return 0
}

# reach <unit> <reason>: selects the unit's tests, once per change.
function reach(unit, reason) {
  if ((unit in reason_of) || skipped(unit, path)) return
  reason_of[unit] = reason
  queue[++queued] = unit
  if (tests_of(unit) != "") {
    placed = 1
    print tests_of(unit) "\t" reason
  }
}

# reach_users <unit> <reason>: reaches what uses the unit by its name.
function reach_users(unit, reason,    i) {
  for (i = 1; i <= unit_count; i++) if ((units[i], unit) in uses) reach(units[i], uses[units[i], unit] "; " reason)
}

# reach_computed <unit> <reason>: reaches what uses the unit as part of
# everything. Nothing reads a README, or runs an entry point, by a computed name.
function reach_computed(unit, reason,    i) {
  for (i = 1; i <= unit_count; i++) {
    if (units[i] in computes && !is_doc(unit) && (units[i] !~ /^orca\// || unit ~ /^orca\// && !is_entry(unit))) reach(units[i], computes[units[i]] "; " reason)
  }
}

# reach_readers <path> <reason>: reaches what reads this one file.
function reach_readers(path, reason,    i) {
  for (i = 1; i <= reads; i++) {
    if (matches(path, read_pattern[i])) reach(unit_of(read_path[i]), read_path[i] " reads " read_pattern[i] "; " reason)
  }
}

BEGIN {
  COMPUTED = "importlib|__import__|runpy|pkgutil" \
    "|([}\"'$*]|%s|[$][A-Za-z_][A-Za-z0-9_]*)[.]py([^A-Za-z0-9_]|$)" \
    "|lib/[\"']?[${*]"
  LISTS = "(listdir|scandir|iterdir|readdirSync|walk|glob)[^\n]*AUTOMATIONS|\"/[*]"
  BOT = "^orca/automations/[^/]+$"

  QUOTE = "[\"'`]"
  SEP = "(/|" QUOTE "[ \t\n]*[,/][ \t\n]*" QUOTE ")"
  NOT_NAME = "[^A-Za-z0-9_-]"
  # In turn: join(dir, "automations"), but not a key; "orca/automations", but no
  # sentence; automations/$name; ../$name; {dir}/../{name}; join(dir, "..", name).
  TO_BOTS = "[,/][ \t\n]*" QUOTE "automations/?" QUOTE "[ \t]*([^: \t]|$)" \
    "|" QUOTE "[^ \t\n\"'`]*/automations/?" QUOTE \
    "|automations/([A-Za-z0-9_${*%]|" QUOTE "[ \t]*[+$])" \
    "|[.][.]/" QUOTE "?[$*]" \
    "|[/}][.][.]/[{]" \
    "|(join|resolve)[(][^\n]*" QUOTE "[.][.]" QUOTE ",[ \t]*[A-Za-z_]"
}

!listing && $0 == "" { listing = 1; next }
!listing { changed[++changes] = $0; next }
{
  files[++file_count] = $0
  exists[$0] = 1
  unit = unit_of($0)
  if (unit == "") next
  if (!(unit in known)) {
    known[unit] = 1
    units[++unit_count] = unit
    if (unit ~ BOT) bot[++bots] = unit
  }
  add_names($0, unit)
}

END {
  # A test that names a deleted README still reads it.
  for (c = 1; c <= changes; c++) {
    path = changed[c]
    if (!is_doc(path) || path in exists) continue
    units[++unit_count] = path
    add_names(path, path)
  }

  # No file holds this byte, so getline reads a whole file at once.
  RS = "\001"
  for (i = 1; i <= file_count; i++) {
    if (unit_of(files[i]) == "" || files[i] ~ /\.(md|png|webp|jpe?g|gif|svg|ico)$/ || files[i] ~ /^\.github\/.*\.ya?ml$/) continue
    if (is_settings(files[i])) add_use(files[i], substr(files[i], 1, length(files[i]) - 12), files[i] " imports its bot")
    scan(files[i])
  }
  use_mentioned()

  # First, so that this is the reason given for a test that a change needs twice.
  for (c = 1; c <= changes; c++) {
    path = changed[c]
    unit = unit_of(path)
    if (unit in known && path in exists && tests_of(unit) != "" && !is_doc(path)) print tests_of(unit) "\tchanged " path
  }
  for (c = 1; c <= changes; c++) {
    path = changed[c]
    unit = unit_of(path)
    reason = ((path in exists) ? "changed " : "deleted ") path
    split("", reason_of)
    queued = placed = 0
    reach_readers(path, reason)
    if (!is_doc(path) && (!(unit in known) || !(path in exists) && (is_tool(path) || path ~ /^orca\/lib\//))) {
      print (path ~ /^orca\// ? "orca/" : "all") "\tcannot tell what uses it; " reason
      continue
    }
    # The tests of a bot read its instructions to the agent, but what imports the
    # bot does not run them.
    if (path ~ /^orca\/.*\.md$/ && !is_doc(path) && tests_of(unit) != "") {
      print tests_of(unit) "\t" reason
      placed = 1
    } else reach(unit, reason)
    for (q = 1; q <= queued; q++) reach_users(queue[q], reason_of[queue[q]])
    if (!placed && !is_doc(path)) print (path ~ /^orca\// ? "orca/" : "all") "\tno test names it; " reason
    by_name = queued
    for (q = 1; q <= queued; q++) {
      if (q > by_name) reach_users(queue[q], reason_of[queue[q]])
      reach_computed(queue[q], reason_of[queue[q]])
    }
  }
}
