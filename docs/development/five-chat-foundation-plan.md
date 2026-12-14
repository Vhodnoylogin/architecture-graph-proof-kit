# Five-chat foundation: scoped recovery and inspection

Status: local candidate. This change addresses two observed or independently checked
entry barriers without claiming complete task execution for any chat.

- Required maps, selected goals and decisions remain verified. Optional direct search retries a
  changing snapshot a bounded number of times and, if the journal remains busy, withholds optional
  results and reports an explicit warning. Another chat editing its report cannot invalidate a
  current mandatory context. Do not label the optional results complete when they were withheld.
- Model diagnostics report each role independently. Insufficient resources or an invalid binding
  for one role do not erase results for the others. A partial report exits nonzero and cannot stand
  in for local inference, critique or a completed Workflow 4 cycle.

Assumptions in the SMT model are abstractions. Unit tests check bounded retry, absence of stale
optional candidates, required-context failures, conflicting decisions and role-specific failures.
An isolated Codex client must additionally
exercise the hooks; package adoption must be rehearsed against a copy of the active journal. Existing
source edit admission, stored evidence, project data and unrelated drafts remain unchanged.

This candidate does not implement autonomous accepted-decision creation, full isolated Dolt writes,
Workflow 2 test invocation, or execution of product-specific acceptance. Those remain separate
required work; neither a successful start nor a diagnostics report proves a chat completed its task.

The product start requests mandatory-only context and explicitly reports that optional discovery
was not requested. Search remains available separately. This avoids holding the journal save lock
while scanning mutable optional documents belonging to other chats.

Client hooks decode incoming JSON bytes as UTF-8 independently of the Windows text code page.
Malformed input continues to deny protected edits.

A formal comparison may retry one process wall-clock timeout with the same pinned runtime,
inputs and solver budgets. A solver unknown or a second timeout remains unproved; other
results are not retried or promoted. The retry does not switch runtimes.
WSL process cleanup remains an environment assumption: three bounded local timeout probes
showed no surviving worker at inspection, not a guarantee for every abnormal termination.

Client results are delivered in bounded pages with explicit hashes and confirmation, scoped to
the current product and chat. A new start or plan invalidates earlier generations, while delayed
older completions cannot publish over the current attempt. Confirmed metadata does not expire
just because a task is long; pending payloads have bounded retention. Long files and directory
listings provide explicit continuation and reject observed changes. A client replay and full
release qualification remain separate obligations.

When a supervised start lacks a journal or checkout registration, recover it only from a verified
installed product binding, clean exact baseline, saved project graph and pinned package projection.
Missing pinned files may be reconstructed from verified local archives without replacing existing
files; interrupted recovery is retryable. Missing or altered trust roots are not silently replaced.
