---
name: drill
description: Run the Red Rabbit promise drill on a spec task or a whole spec through the red-rabbit MCP tools and report which promises each gate let through.
---

# Drill

Use the MCP tools of the `red-rabbit` server only. Never run `python -m redrabbit`, `kiro-cli`, `git worktree` or any other shell command. Write no drill output into the repository.

## Steps

1. When a spec task is the subject, call `task_promises` with `repo`, `spec` and `task`. Use the `matched` Criterion_Ids as the `criteria` of the drill. Report the `unmatched` tokens as not drilled.
2. Commit the implementation changes of the task before the task is marked complete. The drill plants rabbits at `HEAD`, so uncommitted code is not drilled. Never tell the user to commit after completion.
3. Call `drill` with `repo`, `spec`, `rabbits`, `criteria` and `gates` of `examples` and `full`. Add the `reviewer` gate only when the user asked for it.
4. Set `confirm_credits` to true only when the user said in this conversation that the call may cost credits. Otherwise leave it out. A `drill` call with the `reviewer` gate costs credits.
5. When `drill` answers `running`, call `drill_status` with the `job_id` until the state is `done` or `failed`.
6. On exit code 3, relay the `NOT RATED` notice for each gate whose baseline was red. The record and maps are in `out`. Report each available verdict with its Criterion_Id and the first 12 characters of the commit.
7. Report a drill that did not run as `DID_NOT_RUN` with the reason. Never report it as a pass.
8. Write the drill output only to the `out` folder the tool reports, never into the repository.
