# Containment

Containment is Red Rabbit's rules for running a drill safely. Read this before your first drill.

## Containment rules you must know

- Containment is explicit. A human installs it, and a drill that finds it missing or invalid exits 1.
- Run drills on a quiet repository. Around each run the engine compares the repository's files before and after. A difference, including an edit you make while the drill runs, answers DID_NOT_RUN.
- A contained run takes a machine-wide turn. Only one contained run goes at a time per machine and session (Windows), so a second drill waits for the first.
- On Windows, a process launched through WMI or the Task Scheduler that the engine cannot attribute to the run makes the answer DID_NOT_RUN. On Linux, a live child of the engine that is new since the run began and cannot be attributed does the same. The engine never kills such a process, because it may be yours.
- So run drills on a quiet machine with no other heavy jobs, and start no scheduled tasks during a drill.
- Agents get no shell. A hook that cannot start counts as no block in Kiro, so the engine runs a preflight probe before each agent and checks a heartbeat file.
- Three things cannot be detected locally: a push by URL to an unconfigured remote, rabbit code that pushes to a configured remote and deletes what it pushed before the gate exits, and a process launched through a system service under another account. `skeleton/README.md` has the full threat model.
