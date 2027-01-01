"""What test-stuck.sh checks with the built command about pull requests that are on hold."""
import os
import time

from stuck_cases import CANCELLED, CLOSE_PR, Case, job, pull, read, write

REPOSITORY = "OWNER/my-app"


class Holds(Case):
    def ready(self, *jobs):
        f = self.factory(jobs=jobs)
        f.ask_stations()
        return f

    def hold(self, f, code=0, pr="7", time_text="90m", repository=REPOSITORY):
        ran = f.run("hold", repository, pr, "--for", time_text)
        self.assertEqual(ran.returncode, code, ran)
        return ran

    def release(self, f, pr="7"):
        ran = f.run("release", REPOSITORY, pr)
        self.assertEqual(ran.returncode, 0, ran)
        return ran.stdout

    def holds(self, f):
        return read(f"{f.folder}/dark-factory/holds.json")

    def taken(self, f):
        calls = len(f.world["calls"])
        f.next()
        return sorted(id for call in f.world["calls"][calls:] if " take " in call for id in call.split(" take ")[1].split())

    def test_only_jobs_that_change_the_held_pull_request_stay(self):
        f = self.ready(job(7), job(7, id="verify-7", pr_access="reads"), job(8, below=[7]))
        said = self.hold(f).stdout
        self.assertIn("PR #7 of OWNER/my-app is on hold until ", said)
        self.assertIn("for 90 min", said)
        self.assertRegex(f.run("status").stdout, r"fix +PR #7 +waiting .*PR #7 is on hold for \d+ min more")
        self.assertEqual(self.taken(f), ["fix-8", "verify-7"])

    def test_it_holds_in_each_box_of_the_repository_until_it_is_released(self):
        f = self.ready(job(7))
        twin = f"{f.folder}/dark-factory/factories/twin"
        os.makedirs(twin)
        write(f"{twin}/config.yaml", 'repository: owner/My-App\nsource: github\nbot: "bot:abc"\nstations:\n  moody-blues:\n')
        f.run("resume", "twin")
        f.serve_until(lambda: os.path.exists(f"{twin}/jobs.json") and all(s["read_at_seconds"] for s in read(f"{twin}/jobs.json")["stations"]))
        self.hold(f, pr="#7")
        self.assertEqual(self.taken(f), [])
        self.assertEqual(f.run("status").stdout.count("on hold: PR #7 until"), 2)
        self.assertIn("is not on hold any more", self.release(f))
        self.assertEqual(self.taken(f), ["fix-7"])
        self.assertIn("was not on hold", self.release(f))

    def test_it_ends_by_itself_and_then_leaves_the_file_with_the_next_hold(self):
        f = self.ready(job(7))
        self.hold(f, time_text="1h")
        self.hold(f, time_text="1s")
        [held] = self.holds(f)
        time.sleep(max(held["until_seconds"] - time.time(), 0))
        self.assertNotIn("on hold", f.run("status").stdout)
        self.assertEqual(self.taken(f), ["fix-7"])
        self.hold(f, pr="8")
        self.assertEqual([h["pr"] for h in self.holds(f)], [8])

    def test_it_says_when_a_job_that_changes_the_pull_request_goes_on(self):
        f = self.ready(job(7, "running"), job(8), job(9, "running", pr_access="reads"))
        self.assertIn("moody-blues fix", self.hold(f, 3).stderr)
        self.hold(f, 0, pr="9")
        self.assertEqual(self.taken(f), ["fix-8"])
        self.assertIn("moody-blues fix", self.hold(f, 3, pr="8").stderr)
        self.assertEqual([h["pr"] for h in self.holds(f)], [7, 9, 8])

    def test_a_hold_that_would_do_nothing_is_refused(self):
        f = self.ready()
        self.assertIn("There are: OWNER/my-app", self.hold(f, 1, repository="OWNER/my-ap").stderr)
        self.hold(f, 2, pr="fix/*")
        self.hold(f, 2, time_text="2d")
        self.assertFalse(os.path.exists(f"{f.folder}/dark-factory/holds.json"))

    def test_while_the_file_is_broken_nothing_is_handed_out(self):
        f = self.ready(job(7), job(8))
        path = f"{f.folder}/dark-factory/holds.json"
        write(path, "[{")
        self.assertEqual(self.taken(f), [])
        self.assertIn(f"{path} is broken", f.said)
        self.assertIn("Fix: delete the file", self.hold(f, 1).stderr)
        os.unlink(path)
        self.assertEqual(self.taken(f), ["fix-7", "fix-8"])

    def test_the_owner_is_not_asked_about_a_held_pull_request_until_an_hour_after_the_hold(self):
        f = self.factory(pull(7, CANCELLED))
        f.after_an_hour()
        self.hold(f)
        self.assertEqual(f.next(), "")
        self.assertIn("on hold: PR #7 until", f.run("status", "my-app").stdout)
        f.look()
        self.assertEqual(f.file("stuck")["watched"], [])
        self.release(f)
        f.turn()
        self.assertEqual([w["quiet_seconds"] for w in f.file("stuck")["watched"]], [0])
        self.assertEqual(f.next(), "")
        f.after_an_hour()
        self.assertIn("Asked on item 1", f.next())

    def test_an_answer_to_an_older_question_does_nothing_to_a_held_pull_request(self):
        f = self.asked_about(pull(7, CANCELLED))
        self.hold(f)
        f.say(CLOSE_PR)
        f.look()
        f.next()
        self.assert_withdrawn(f)
