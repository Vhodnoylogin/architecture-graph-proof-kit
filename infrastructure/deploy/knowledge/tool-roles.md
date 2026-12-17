# Tool roles

Version projects/ID/architecture/tool-roles.json in the journal. Example

    {"project":"demo","roles":[{"id":"proof","capabilities":["theorem-checking"],"formats":["lean4"]}]}

Omit formats for a new task with no existing proof files. A role describes a
capability. Existing proof readers still need their native formats and versions.
A generic role binding cannot attest an existing proof or replace a W4 adapter.

Run workspace.py --project ID tool-roles. Deployment and audit report missing
bindings as research. For an unactivated workspace replace --project ID with
--manifest FILE --machine FILE. Pass --input FILE containing {"role":"proof"}
to survey host resources. The main model checks current official releases,
compatibility, supported hardware, license and provenance. Explain tradeoffs
and ask the owner about material alternatives. Prefer an adequate existing
profile. Use tool_hub.py bind after installing a multi-file distribution in
the host catalogue. Never execute a downloaded install script from a journal.

Pass a local, reviewed input to workspace.py --project ID --input FILE --apply
tool-roles with role and an ordered candidates array. Each candidate supplies
profile, capabilities, formats, version, HTTPS source, reason, binary sha256
and probe with args, optional stdin and outputSha256. Use an independently
known answer for the required capability. A version string is insufficient.
For standalone executables add install with HTTPS url, exact bytes and resources
(cpu_slots, ram_mib and optionally vram_mib). Review the publisher digest
independently. Apply may download and execute that program. Keep this input
local. A failed candidate can fall back to the next reviewed candidate.

Use tool_hub.py run-role --project ID proof ARGS to run via the host queue.
Changed role specifications and profiles require qualification again.
The model performs web research during deployment. No background updates.
