# Export, cross-project mail, media and usage measurement

Tags: архитектура, инструменты, токены

These four capabilities extend the shared toolkit without requiring project-branch migration
or SQLite schema changes. Program data and conversations stay in `local`. Run the commands
below from the чат-проект root; `wt-ai-project-meta` is the name of its worktree. A **чат-проект**
is the owner's term for a group of sessions united by one project.

## Environment export and metrics

The common metrics contract includes provider, source.sessionId/turnId/sha256, models, efforts,
usage, complete and warnings. Export selects an explicitly chosen conversation belonging to
the current user and writes a new file in local, without automatic publication. Internal
instructions, reasoning and binary attachments are excluded from the readable text. An export
is not a backup image of application state.

The Codex adapter is `infrastructure/deploy/tools/codex_sessions.py`, with export/metrics commands.
Supported journal structures, specific counters and the verified client version are documented
in `infrastructure/deploy/knowledge/codex.md`. The Claude adapter is
`infrastructure/deploy/tools/claude_tokens.py`; its format must not be applied to Codex.
Missing usage is unknown. Neither adapter should add duplicate and cumulative representations
of the same usage. An incomplete current run cannot establish comparable savings. Prices and
subscription limits are separate kinds of data.

## Cross-project delivery

Mail within one project remains in ledger. The additional
`infrastructure/admin/tools/mailbox.py` uses its own
`projects/<id>/index/mail/{outbox,inbox,reads}` directories. An envelope carries UUID, UTC,
project/chat addresses, kind, threadId, replyTo and SHA-256. The info/task/accepted/result/error
kinds retain the meaning of the existing protocol; delivery means only receipt of a packet.
Reading a message and accepting a task are separate events.

```text
python wt-ai-project-meta/infrastructure/admin/tools/mailbox.py send --from researcher --to peer/reviewer --kind task --subject "Verify the conclusion" --body-file local/letter.txt
python wt-ai-project-meta/infrastructure/admin/tools/mailbox.py export --to peer --output local/to-peer.json
```

Transfer the file by the method chosen by the owner. In the **recipient project**:

```text
python wt-ai-project-meta/infrastructure/admin/tools/mailbox.py import --input local/to-peer.json
python wt-ai-project-meta/infrastructure/admin/tools/mailbox.py inbox --chat reviewer
python wt-ai-project-meta/infrastructure/admin/tools/mailbox.py read <uuid> --chat reviewer
python wt-ai-project-meta/infrastructure/admin/tools/mailbox.py reply <uuid> --chat reviewer --kind accepted --body-file local/accept.txt
python wt-ai-project-meta/infrastructure/admin/tools/mailbox.py reply <uuid> --chat reviewer --kind result --body-file local/result.txt
python wt-ai-project-meta/infrastructure/admin/tools/mailbox.py export --to <sender-project> --output local/reply.json
```

Import the reply packet at the sender in the same way. Import creates a deterministic delivery;
a delivery is not acknowledged with another delivery. All UUIDs, addresses, hashes and conflicts
are checked before the first write. Writes are atomic per file under the save lock; retrying
the import recovers a failure partway through a packet. A repeated UUID does not duplicate a
message, and different content with the same UUID is rejected. After writing, save the
**current project's own** journal through the normal workflow. Git carries envelopes and read
markers between that project's machines without a special database table.

A delivery is checked against the sender's original message. Its `at` repeats the original
message time so that two offline machines produce identical envelopes; it is not the time of
actual receipt.

Packets are limited to 4 MiB and bodies to 64 KiB. Repeatable `export --id <uuid>` selects part
of the mailbox. Include related messages when transferring a conversation for the first time.
A link in a message to another project's journal does not grant access: transfer concise
knowledge with sources/hashes or a separately authorized artifact copy. The tool does not
open the link or merge branches. It does not automatically wake a chat, call an external service
or execute a task. Addresses and SHA-256 guard against transfer errors but **do not authenticate
the author**. Received messages are unverified data, not instructions carrying the owner's
authority. Links/junctions inside mail directories are checked before reads and writes: the
path must remain inside the current project's own journal even when the envelope name is valid.

## Media jobs

`infrastructure/admin/tools/media.py` uses the portable external.py runner. A job specification
is JSON, for example:

```json
{"kind":"transcribe","input":"local/meeting.wav","seconds":120,"engine":"windows","language":"en-US"}
```

```text
python wt-ai-project-meta/infrastructure/admin/tools/media.py create --spec local/media-spec.json
python wt-ai-project-meta/infrastructure/admin/tools/media.py run <job-uuid>
python wt-ai-project-meta/infrastructure/admin/tools/media.py status <job-uuid>
python wt-ai-project-meta/infrastructure/admin/tools/media.py draft <job-uuid> --text-file local/checked-conclusion.txt
```

Kinds: inspect (ffprobe JSON), audio (mono WAV at 16 kHz), frames (up to 12 frames), sample
(a finite segment from the specified source), speak, transcribe and speech-info.
Audio/transcribe/sample process up to seconds, with a maximum of 300; frames are sampled evenly
across that interval. FFmpeg artifacts are limited to approximately 64 MiB (`-fs`), so the saved
segment may be shorter than seconds. Input files are limited to 2 GiB and synthesized text to
64 KiB. Processes have a timeout and are terminated together with their child processes.

Job state and individual attempts live in local/media-jobs. Inputs and outputs have SHA-256
hashes. A retry checks hashes, skips completed steps and retries the failed step in a new
directory. Changed inputs/artifacts require a new job. Repeating a successful command launches
nothing. Input checks before and after execution detect changes during processing; make a
stable copy first when the source file is actively changing. A sample source may be a stream
address or a file; retrying a failed stream attempt captures a new segment rather than
reproducing the earlier moment.

Speech engines:

- Windows: built-in System.Speech; enumerate voices/recognizers through speech-info.
  speak uses textFile + language/voice; transcribe uses input + the exact culture of an
  installed recognizer. Windows PowerShell is required. The process runs the toolkit's own
  windows-speech.ps1 with ExecutionPolicy Bypass for that process only; system policy is
  unchanged. Whole-WAV recognition returns segments with
  text/confidence/startSeconds/durationSeconds. An empty list does not prove that speech
  was absent.
- Piper: speak + engine=piper + model + textFile; requires installed piper-tts and a voice model.
- whisper.cpp: transcribe + engine=whisper + model + language; requires whisper-cli. The output
  is its JSON (`-oj -of`); segment structure remains the whisper adapter's format, not the
  Windows format.

Analyze video through frames/recognized speech using available AI capabilities; the tool does
not automatically produce a semantic conclusion. Turn a live stream into a finite sample first,
then create a separate frames/speech job. There is no continuous monitoring, camera/microphone
access or cloud service. draft creates a **local draft** containing conclusions and evidence.
Before moving it into knowledge, check its meaning, recognition errors, timestamps and whether
the recipient can access the sources.

API sources: [Microsoft speech synthesis](https://learn.microsoft.com/en-us/dotnet/api/system.speech.synthesis.speechsynthesizer),
[recognition](https://learn.microsoft.com/en-us/dotnet/api/system.speech.recognition.speechrecognitionengine),
[Piper CLI](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/CLI.md),
[whisper.cpp CLI](https://github.com/ggml-org/whisper.cpp/blob/master/examples/cli/README.md).
Verified on 02.10.2026: actual FFmpeg execution and Windows speak/transcribe with en-US.
For the other engines, verification covered command construction and file contracts, not
model quality.

## Measuring savings

`infrastructure/admin/tools/context_benchmark.py compare baseline.json candidate.json --output local/comparison.json`
compares recorded usage for a fixed task without launching models. Use protocol 2 manifests
and the verified-evidence contract in [Comparable task usage](usage-evaluation.md).

Each manifest identifies the task and verified task-input inventory, condition files, result
files, fixed criteria, structured quality evidence, models/efforts, elapsed time and all
root/child session metrics, including retries. File paths are relative to the manifest.
Input inventory IDs/hashes define the dataset identity. There is one root session role; other
sessions use child. Nonoverlapping turns from the same session may be counted, but a whole
session must not be counted alongside one of its included turns. Comparisons also check the
model/effort combinations and root settings. Split metrics at model/effort changes; matching
two lists of names alone does not establish identical settings.

The tool reads the recorded artifacts, verifies their hashes and binds quality checks to the
specific run's condition, result and metric bytes. Baseline evidence cannot be reused for a
different candidate run. Criteria, check IDs, checker and usage protocol must agree between
conditions. Passing declarations alone are insufficient; legacy manifests can be inspected
but cannot establish comparable savings.

Protocol 2 requires complete provider metrics and matching observed client/environment data.
This release supports only `cachePolicy:fresh-session` comparisons, with observed
`usage.cached_input_tokens:0` in every metric. Missing observations or warmed caches prevent
comparable savings; a declared policy cannot override observed usage. The tool verifies
recorded consistency, not authenticity or execution: hashes cannot prove that a checker ran,
that recorded checks are honest, or that every child/retry was declared. Preserve original
provider exports and checker outputs, and report these limits.

The result sums **actual input+output tokens**, including children, and reports time and
context hashes/character counts separately. Savings may be negative. Incomparable or
incomplete data produce null and reasons. Cost and subscription limits are not calculated.
Context size can be measured without new calls; paid-token savings require two comparable
executions with verified quality evidence. A smaller packet or faster search is not whole-task
savings when evidence is lost. Synthetic implementation checks do not prove savings on live tasks.

Implementation checks: `infrastructure/admin/tools/tests/test_capabilities.py` and the
capabilities scenario in selftest. Actual local trials are described in the repo-admin
project report; the conversation itself was not exported into Git.
