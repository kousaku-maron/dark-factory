# Instructions for a worker: `fix` and `improve`

These go with step 6 of SKILL.md, in the spec of a bundle whose tasks have the `action` `fix` or `improve`.

First read the SKILL.md of mstack's `/capture`. Save images and videos to files and put their paths in the report.

Before changing code, check each task's goal: with `git blame` and `git log` on the lines the issue is about, confirm the goal PR (`goal.key`) made them. When another PR did, leave the task out of the PR and put it in the report's `retarget` with the PR you found and how. Do not fix it under the wrong goal.

When `branch_pushed` is true, the bundle's branch may hold the work of an earlier worker already. So do step 1 below on the default branch, and the other steps on the bundle's branch. When that branch already does all that the task asks, change no code in step 2: confirm it in step 3, complete the PR, and list the task in `handled`.

`fix` (defect):

1. Reproduce it twice in the real UI. The second time, replay the saved script.
2. If it reproduces, fix the cause in one pass. If it does not, report what you tried and leave that task out of the PR.
3. Replay the same script to confirm the fix.

`improve` (improvement):

1. Record the current behavior in the real UI. Save the script.
2. Change it to what the task asks for. Do not stop because of size.
3. Record the result with the same script.

The PR description has a "Target PR" section: the goal PR's URL and each task's goal evidence.
