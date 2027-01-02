"""Tests for `dark-factory status` and `dark-factory status --json` with the built command."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest

BUILT = os.environ["DARK_FACTORY_BUILT"]
ALL_STATIONS = ("aerosmith", "moody-blues", "crazy-diamond", "harvest", "sticky-fingers")
STATIONS = ("aerosmith", "harvest")


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as file:
        file.write(text)
    os.chmod(path, mode)


def skill_stub(source):
    return f"---\nname: station\n---\n\nRead `{source}` and follow it. It is this skill's full text.\n"


class Status(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)
        self.home = os.path.join(self.folder, "dark-factory")
        self.bots = os.path.join(self.folder, "home", ".orca", "bots")
        self.bot = os.path.join(self.bots, "a bot")
        self.other_bot = os.path.join(self.bots, "b bot")
        self.checkout = os.path.join(self.folder, "checkout")
        self.program = os.path.join(self.home, "bin", "dark-factory")
        self.env = {
            "HOME": os.path.join(self.folder, "home"),
            "PATH": os.path.join(self.folder, "bin"),
            "DARK_FACTORY_HOME": self.home,
        }
        os.makedirs(self.env["PATH"], exist_ok=True)
        self.install("0.2.0", ALL_STATIONS)
        self.make_bot(self.bot, "abc", "A bot")
        self.make_bot(self.other_bot, "xyz", "B bot")
        self.link_current(self.bot, STATIONS)
        write(os.path.join(self.home, "config.yaml"), "sources:\n  github:\n    kind: github\n")
        self.write_box("my-app", "OWNER/my-app", "bot:abc", STATIONS)
        self.write_state("0.2.0", "my-app", "OWNER/my-app", "bot:abc", STATIONS)

    def install(self, version, stations, link_current=True):
        folder = os.path.join(self.home, "versions", version)
        write(os.path.join(folder, "VERSION"), version + "\n")
        shutil.copy(BUILT, os.path.join(folder, "dark-factory"))
        for station in stations:
            write(os.path.join(folder, "stations", station, "scripts", "jobs.py"), "")
            write(os.path.join(folder, "stations", station, "skills", station, "SKILL.md"), "")
        if link_current:
            cur = os.path.join(self.home, "current")
            if os.path.lexists(cur):
                os.unlink(cur)
            os.symlink(os.path.join("versions", version), cur)
            os.makedirs(os.path.join(self.home, "bin"), exist_ok=True)
            bin_link = os.path.join(self.home, "bin", "dark-factory")
            if os.path.lexists(bin_link):
                os.unlink(bin_link)
            os.symlink(os.path.join("..", "current", "dark-factory"), bin_link)

    def make_bot(self, path, bot_id, name):
        write(os.path.join(path, "bot.json"), json.dumps({"id": bot_id, "name": name}))

    def link_current(self, bot_path, stations):
        for station in stations:
            slink = os.path.join(bot_path, "scripts", station)
            os.makedirs(os.path.dirname(slink), exist_ok=True)
            if os.path.lexists(slink):
                os.unlink(slink)
            os.symlink(os.path.join(self.home, "current", "stations", station, "scripts"), slink)
            source = os.path.join(self.home, "current", "stations", station, "skills", station, "SKILL.md")
            write(os.path.join(bot_path, "skills", station, "SKILL.md"), skill_stub(source))

    def write_box(self, name, repo, bot, stations):
        lines = [f"repository: {repo}", "source: github", f'bot: "{bot}"', "stations:"]
        lines.extend(f"  {s}:" for s in stations)
        write(os.path.join(self.home, "factories", name, "config.yaml"), "\n".join(lines) + "\n")

    def write_state(self, version, name, repo, bot, stations):
        cfg = "\n".join([f"repository: {repo}", "source: github", f'bot: "{bot}"', "stations:", *[f"  {s}:" for s in stations]]) + "\n"
        state = {
            "version": version,
            "ran_at_seconds": int(time.time()),
            "factories": [{
                "name": name,
                "last_right": {"sources": "sources:\n  github:\n    kind: github\n", "config": cfg},
                "access": "Readable",
            }],
        }
        write(os.path.join(self.home, "state.json"), json.dumps(state))

    def run_status(self, *args):
        return subprocess.run([self.program, "status", *args], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def status_both(self, *args):
        text = self.run_status(*args)
        raw = self.run_status(*args, "--json")
        self.assertEqual((text.returncode, raw.returncode), (0, 0), (text, raw))
        return text.stdout, json.loads(raw.stdout)

    def snapshot(self):
        found = {}
        for folder, dirs, names in os.walk(self.folder):
            dirs.sort()
            found[folder] = "dir"
            for name in sorted(names):
                path = os.path.join(folder, name)
                if os.path.islink(path):
                    found[path] = "link:" + os.readlink(path)
                else:
                    with open(path, "rb") as file:
                        found[path] = hashlib.sha256(file.read()).hexdigest()
        return found

    def test_all_current_and_read_only(self):
        before = self.snapshot()
        text, data = self.status_both()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(data["installed"]["version"], "0.2.0")
        self.assertEqual(data["installed"]["current_state"], "there")
        self.assertEqual(data["installed"]["current_link"], "versions/0.2.0")
        self.assertEqual([s["name"] for s in data["installed"]["stations"]], list(ALL_STATIONS))
        self.assertTrue(all(s["script"] and s["skill"] for s in data["installed"]["stations"]))
        self.assertEqual(data["outdated"], [])
        self.assertEqual(data["problems"], [])
        self.assertEqual(len(data["bots"]), 1)
        parts = {(p["station"], p["kind"]): p for p in data["bots"][0]["parts"]}
        for station in STATIONS:
            self.assertEqual(parts[(station, "script")]["state"], "current")
            self.assertEqual(parts[(station, "script")]["version"], "0.2.0")
            self.assertEqual(parts[(station, "skill")]["state"], "current")
            self.assertEqual(parts[(station, "skill")]["version"], "0.2.0")
        self.assertIn("Installed: version 0.2.0 (current -> versions/0.2.0)", text)
        self.assertIn("stations       aerosmith, moody-blues, crazy-diamond, harvest, sticky-fingers", text)
        self.assertIn("Parts:\n  bot:abc (A bot,", text)
        self.assertNotIn("Outdated:", text)
        self.assertNotIn("Problems:", text)

    def test_outdated_direct_outside_local_missing_and_broken(self):
        # Old version 0.1.0 kept on disk beside 0.2.0.
        self.install("0.1.0", ALL_STATIONS, link_current=False)
        # aerosmith script -> outdated 0.1.0; aerosmith skill -> direct versions/0.2.0 (bypasses current).
        os.unlink(os.path.join(self.bot, "scripts", "aerosmith"))
        os.symlink(os.path.join(self.home, "versions", "0.1.0", "stations", "aerosmith", "scripts"), os.path.join(self.bot, "scripts", "aerosmith"))
        write(os.path.join(self.bot, "skills", "aerosmith", "SKILL.md"), skill_stub(os.path.join(self.home, "versions", "0.2.0", "stations", "aerosmith", "skills", "aerosmith", "SKILL.md")))
        # harvest script -> checkout outside current; harvest skill -> broken stub.
        write(os.path.join(self.checkout, "harvest", "scripts", "jobs.py"), "")
        os.unlink(os.path.join(self.bot, "scripts", "harvest"))
        os.symlink(os.path.join(self.checkout, "harvest", "scripts"), os.path.join(self.bot, "scripts", "harvest"))
        write(os.path.join(self.bot, "skills", "harvest", "SKILL.md"), skill_stub(os.path.join(self.checkout, "gone", "SKILL.md")))
        # Extra box with local copy and missing skill.
        self.write_box("other", "OWNER/other", "bot:xyz", ("harvest",))
        write(os.path.join(self.other_bot, "scripts", "harvest", "jobs.py"), "")

        text, data = self.status_both()
        by_key = {(b["bot"], p["station"], p["kind"]): p for b in data["bots"] for p in b["parts"]}
        self.assertEqual((by_key[("bot:abc", "aerosmith", "script")]["state"], by_key[("bot:abc", "aerosmith", "script")]["version"]), ("outdated_version", "0.1.0"))
        self.assertEqual((by_key[("bot:abc", "aerosmith", "skill")]["state"], by_key[("bot:abc", "aerosmith", "skill")]["version"]), ("outside_current", "0.2.0"))
        self.assertEqual((by_key[("bot:abc", "harvest", "script")]["state"], by_key[("bot:abc", "harvest", "script")]["version"]), ("outside_current", None))
        self.assertEqual(by_key[("bot:abc", "harvest", "skill")]["state"], "broken")
        self.assertEqual(by_key[("bot:xyz", "harvest", "script")]["state"], "local_copy")
        self.assertEqual(by_key[("bot:xyz", "harvest", "skill")]["state"], "missing")
        self.assertEqual(len(data["outdated"]), 6)
        self.assertIn("Outdated:", text)
        self.assertIn("outdated (0.1.0)", text)
        self.assertIn("outside current (0.2.0)", text)
        self.assertIn("bypassing current", text)
        self.assertIn("local copy", text)
        self.assertIn("broken", text)
        self.assertIn("missing", text)

        # Filtering by box only reports that box's bot.
        _, filtered = self.status_both("other")
        self.assertEqual([b["bot"] for b in filtered["bots"]], ["bot:xyz"])
        self.assertEqual(len(filtered["outdated"]), 2)
        rev = self.run_status("--json", "other")
        self.assertEqual(rev.returncode, 0)
        self.assertEqual([b["bot"] for b in json.loads(rev.stdout)["bots"]], ["bot:xyz"])

    def test_bundle_missing_stations_and_broken_or_missing_current(self):
        # Remove harvest skill and sticky-fingers completely from current bundle.
        os.unlink(os.path.join(self.home, "current", "stations", "harvest", "skills", "harvest", "SKILL.md"))
        shutil.rmtree(os.path.join(self.home, "current", "stations", "sticky-fingers"))
        text, data = self.status_both()
        self.assertIn("harvest (no skill)", text)
        self.assertIn("(missing: sticky-fingers)", text)
        bundle_outdated = [o for o in data["outdated"] if o["kind"] == "bundle"]
        self.assertEqual([o["stations"] for o in bundle_outdated], [["harvest"], ["sticky-fingers"]])

        # Break current symlink (keep bin/dark-factory pointing to versions/0.2.0 directly).
        os.unlink(os.path.join(self.home, "bin", "dark-factory"))
        os.symlink(os.path.join(self.home, "versions", "0.2.0", "dark-factory"), os.path.join(self.home, "bin", "dark-factory"))
        os.unlink(os.path.join(self.home, "current"))
        os.symlink(os.path.join("versions", "9.9.9"), os.path.join(self.home, "current"))
        text, data = self.status_both()
        self.assertEqual(data["installed"]["current_state"], "broken")
        self.assertIn("current -> versions/9.9.9 is broken", text)
        self.assertEqual(data["outdated"][0]["kind"], "current")
        self.assertEqual(data["outdated"][0]["state"], "broken")

        # Remove current symlink entirely (pre-PR #552 layout).
        os.unlink(os.path.join(self.home, "current"))
        text, data = self.status_both()
        self.assertEqual(data["installed"]["current_state"], "missing")
        self.assertEqual(data["installed"]["version"], "0.2.0")
        self.assertIn("current is missing", text)
        self.assertEqual(data["outdated"][0]["kind"], "current")
        self.assertEqual(data["outdated"][0]["state"], "missing")

    def test_current_version_wins_over_stale_bin_link(self):
        # Old version 0.1.0 kept on disk beside 0.2.0; bin/dark-factory still points to 0.1.0 while current -> 0.2.0.
        self.install("0.1.0", ALL_STATIONS, link_current=False)
        bin_link = os.path.join(self.home, "bin", "dark-factory")
        os.unlink(bin_link)
        os.symlink(os.path.join(self.home, "versions", "0.1.0", "dark-factory"), bin_link)
        # Keep aerosmith script and harvest skill on current/; point aerosmith skill -> versions/0.1.0 and harvest script -> versions/0.2.0.
        write(os.path.join(self.bot, "skills", "aerosmith", "SKILL.md"), skill_stub(os.path.join(self.home, "versions", "0.1.0", "stations", "aerosmith", "skills", "aerosmith", "SKILL.md")))
        os.unlink(os.path.join(self.bot, "scripts", "harvest"))
        os.symlink(os.path.join(self.home, "versions", "0.2.0", "stations", "harvest", "scripts"), os.path.join(self.bot, "scripts", "harvest"))

        text, data = self.status_both()
        self.assertEqual(data["installed"]["version"], "0.2.0")
        self.assertIn("Installed: version 0.2.0 (current -> versions/0.2.0)", text)
        parts = {(p["station"], p["kind"]): p for p in data["bots"][0]["parts"]}
        self.assertEqual((parts[("aerosmith", "script")]["state"], parts[("aerosmith", "script")]["version"]), ("current", "0.2.0"))
        self.assertEqual((parts[("harvest", "skill")]["state"], parts[("harvest", "skill")]["version"]), ("current", "0.2.0"))
        self.assertEqual((parts[("aerosmith", "skill")]["state"], parts[("aerosmith", "skill")]["version"]), ("outdated_version", "0.1.0"))
        self.assertEqual((parts[("harvest", "script")]["state"], parts[("harvest", "script")]["version"]), ("outside_current", "0.2.0"))
        self.assertIn("points to version 0.1.0", text)
        self.assertIn("not 0.2.0.", text)
        self.assertIn("points directly to versions/0.2.0", text)

        # When current/VERSION cannot be read, fall back to the executable's VERSION.
        os.unlink(os.path.join(self.home, "versions", "0.2.0", "VERSION"))
        text, data = self.status_both()
        self.assertEqual(data["installed"]["version"], "0.1.0")
        self.assertIn("Installed: version 0.1.0 (current -> versions/0.2.0)", text)

    def test_missing_bot_and_bad_usage(self):
        self.write_box("my-app", "OWNER/my-app", "bot:nobody", STATIONS)
        self.write_state("0.2.0", "my-app", "OWNER/my-app", "bot:nobody", STATIONS)
        text, data = self.status_both()
        self.assertIsNotNone(data["bots"][0]["missing"])
        self.assertEqual(data["outdated"][0]["kind"], "bot")
        self.assertIn("bot:nobody (missing:", text)
        for bad in (("--bad",), ("a", "b"), ("a", "--json", "c")):
            self.assertEqual(self.run_status(*bad).returncode, 2, bad)

    def test_current_miswiring_vs_direct_version_messages(self):
        # harvest script -> relative current/ pointing to aerosmith; harvest skill -> abs current/ pointing to aerosmith.
        harvest_script = os.path.join(self.bot, "scripts", "harvest")
        os.unlink(harvest_script)
        rel_wrong = os.path.relpath(os.path.join(self.home, "current", "stations", "aerosmith", "scripts"), os.path.dirname(harvest_script))
        os.symlink(rel_wrong, harvest_script)
        write(os.path.join(self.bot, "skills", "harvest", "SKILL.md"), skill_stub(os.path.join(self.home, "current", "stations", "aerosmith", "skills", "aerosmith", "SKILL.md")))
        # aerosmith script -> direct versions/0.2.0; aerosmith skill -> direct versions/0.2.0.
        aero_script = os.path.join(self.bot, "scripts", "aerosmith")
        os.unlink(aero_script)
        os.symlink(os.path.join(self.home, "versions", "0.2.0", "stations", "aerosmith", "scripts"), aero_script)
        write(os.path.join(self.bot, "skills", "aerosmith", "SKILL.md"), skill_stub(os.path.join(self.home, "versions", "0.2.0", "stations", "aerosmith", "skills", "aerosmith", "SKILL.md")))

        _, data = self.status_both()
        by_key = {(o["stations"][0], o["kind"]): o for o in data["outdated"]}
        self.assertEqual(by_key[("harvest", "script")]["state"], "outside_current")
        self.assertIn("points through current to an unexpected target", by_key[("harvest", "script")]["what"])
        self.assertNotIn("bypassing current", by_key[("harvest", "script")]["what"])
        self.assertEqual(by_key[("harvest", "skill")]["state"], "outside_current")
        self.assertIn("points through current to an unexpected target", by_key[("harvest", "skill")]["what"])
        self.assertNotIn("bypassing current", by_key[("harvest", "skill")]["what"])
        self.assertEqual(by_key[("aerosmith", "script")]["state"], "outside_current")
        self.assertIn("points directly to versions/0.2.0", by_key[("aerosmith", "script")]["what"])
        self.assertIn("bypassing current", by_key[("aerosmith", "script")]["what"])
        self.assertEqual(by_key[("aerosmith", "skill")]["state"], "outside_current")
        self.assertIn("points directly to versions/0.2.0", by_key[("aerosmith", "skill")]["what"])
        self.assertIn("bypassing current", by_key[("aerosmith", "skill")]["what"])
