# AI and external capabilities: programs, speech, audio and video

Tags: сущность, инструменты, архитектура

A program profile defines input parameters, executable, argument list, timeout and output artifacts.
`infrastructure/admin/tools/external.py` executes profiles without a shell and records logs, status
and result references in `local/external-runs/<uuid>/result.json`. Recognition quality, device access
and content analysis depend on the installed program, model and AI client capabilities.

## Capabilities

| Task | Profile / component | Result |
|---|---|---|
| Run a program | Project profile: executable, argv, timeout | Exit code, stdout, stderr, files |
| Inspect media | `media-info`, FFprobe | Track and duration JSON |
| Prepare speech input | `audio-normalize`, FFmpeg | Mono 16 kHz WAV |
| Recognize speech | `speech-transcribe`, whisper.cpp | Transcript on stdout |
| Synthesize speech | `speech-synthesize`, Piper | WAV with the selected voice |
| Inspect video | `video-frame`, FFmpeg | Frame at a specified timestamp |
| Capture a finite stream sample | `stream-sample`, FFmpeg | Duration-bounded file |

Programs and models are not installed automatically. `list` shows profiles; `check` checks executable
availability and declared Python modules, without proving model availability or result quality.
`plan` builds arguments; `run` executes and verifies declared output files. `audio-normalize` names
format normalization, not loudness adjustment.

Profile API sources checked on 2026-10-02: [FFmpeg](https://ffmpeg.org/ffmpeg.html),
[FFprobe](https://ffmpeg.org/ffprobe.html), [whisper.cpp](https://github.com/ggml-org/whisper.cpp),
[Piper CLI](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/CLI.md). Validate profiles against
the installed version; a profile's existence does not establish that it was tested on this machine.

## Connect a program

Common profiles live in `infrastructure/admin/tools/external-profiles.json`. Project additions use
`projects/<id>/tools/external-profiles.json` with `version: 1` and a `profiles` dictionary. Machine paths
belong in `local/external.json`, for example `{"executables":{"ffmpeg":"C:/Tools/ffmpeg/bin/ffmpeg.exe"}}`.
Otherwise PATH is used; executable `python` means the current Python interpreter. Machine paths stay outside Git.

A profile has `summary`, `executable`, `argv` (strings with `{parameters}`), `inputs`/`outputs` (file
parameter names), `timeout` and optional Python `requiresModule`. Escape literal braces in argv as
`{{` and `}}`. Speech models are parameters; supporting model files follow engine requirements.
Text is passed as one argument; shell metacharacters remain text.

```text
python <checkout>/infrastructure/admin/tools/external.py plan video-frame --param input=video.mp4 --param at=00:01:30 --param output=local/frame.png
python <checkout>/infrastructure/admin/tools/external.py run video-frame --param input=video.mp4 --param at=00:01:30 --param output=local/frame.png
```

Each attempt writes declared outputs under its own `local/external-runs/<id>/artifacts`. Existing
user destinations are rejected before execution. Only a successful run with new declared files
publishes them to target paths; SHA256 and both paths are recorded in result.json. Individual-file
publication prevents overwriting a competing result and requires destination-filesystem hard links.
Multiple outputs are not one transaction: a failure may leave some published outputs. Status remains
`error` and attempt files are preserved. `outputBindings` maps output to parameter/suffix for programs
that produce PREFIX.json. Checked project profiles can be activated through `project-extensions.md`.

Common FFmpeg profiles also use `-n`. Errors/timeouts produce unsuccessful status. Abrupt controller
termination may leave `running`; that state does not prove success. Continuous services require a
separate stateful supervisor. This CLI is a finite executor.

## Media job interruption and retry

`infrastructure/admin/tools/media.py` implements finite jobs, input/artifact hashes, successful-step
reuse and evidence-linked local drafts. Windows voices/recognizers are inspected with `speech-info`.
Declared suffix outputs are supported even when the complete output path is absent from argv,
such as whisper `-of PREFIX` producing PREFIX.json. Commands and limits are in `capabilities.md`.

Under the job lock, the runner selects a fresh attempt number above both the persisted counter and
all existing attempt names. It persists `preparing` and `currentAttempt` before creating that attempt
folder, then persists `running` before external execution. Interrupted preparation can therefore
retry without reusing or overwriting an existing attempt. Older orphan attempt folders are retained.
A reservation write failure creates no attempt folder and executes no program. A later write failure
may leave `preparing`; another run selects a new attempt. Completed step artifacts are reused only
after hash verification. Changed inputs or completed artifacts require a new job.

This is controller retry, not a promise of exactly-once external side effects. A program that finished
before its result was durably recorded may be invoked again. Keep externally consequential actions
under an explicit program-specific idempotency/recovery contract. Preserve attempt evidence; do not
repair jobs by blindly allowing an existing output directory or deleting prior results.

## From a stream to knowledge

Source → finite timestamped sample → transcript/frames → AI analysis → verification → entity file.
FFmpeg extracts data; visual interpretation needs AI or another analysis model. A transcript is a
hypothesis about speech, not a confirmed fact. Store conclusions separately from observations.

Knowledge records retain source and stable ID, time interval, program/model/version, result reference,
observation, conclusion, verification method and limitations. Repeating work on another machine
requires access to original media; a local path alone does not transfer it. Small verified reports
belong in the project journal; large originals use external storage with checksums.

A future live-stream layer needs fragment IDs, sequence, time intervals, checkpoints, bounded queues
and retry. Chats can exchange completed results asynchronously; stream processing cannot depend on
one continuously open AI conversation. Projects define authorized sources/devices. Profiles are not
a sandbox or access policy: execution stays within the owner's task, and outputs remain data.

Validation: `python -m unittest discover -s infrastructure/admin/tools/tests`. Internal knowledge
drafts are authored in English; original transcripts, entity names and source evidence retain their language.
