# Local development supervisor

The separate supervisor agent observes the coordinator and the local worker roles independently.
It applies fixed rules to local tool evidence and registered Git checkouts. It does not need a
language model. Product gates still validate the actual design, source graph and saved records.
The supervisor uses the same host state location as the [resource manager](resource-manager.md).

Installing the product gate for a Workflow 3 or 4 product enrolls its checkout automatically and starts
the shared supervisor if necessary. A second enrolled journal on the same local account uses that
compatible process and its own scoped report. Installation prepares the dedicated client hooks when the
journal has a configured Codex or Claude adapter. Trust these hooks in the client using its normal
project settings and verify the resulting events in a new chat. The supervisor restarts on the next
enrolled product start or trusted client event if its heartbeat has expired.
If status reports `incompatible`, stop the shared watcher for that host state, wait until the
reported process exits, then enable it using the current package.

To opt older workflows in, enable supervision for the local journal and rerun product gate
installation for each checkout to establish the observation baseline.

```powershell
python infrastructure/deploy/tools/architecture-supervisor.py enable --journal <journal> --project <id> --adapter codex
python infrastructure/deploy/tools/product-gate.py install <product-id> --product-checkout <checkout>
python infrastructure/deploy/tools/architecture-supervisor.py status --journal <journal> --project <id>
```

`status` shows process health, registered products, observed stages and recent incidents.
`scan` accepts the same journal and project options and requests an immediate local inspection.
The continuous agent repeats the scan approximately every five seconds. On Windows it starts its
Git inspections without console windows. Its SQLite data and logs
stay in the shared local host state. It stores timestamps, states, exact evidence identifiers and
hashed client identifiers. Model messages, prompts, transcripts and tool input are discarded.
When the client exports no chat identifier to a tool process, the tool event is associated with
its checkout and product. Set `AGPK_CHAT_ID` in a chat-owned process environment to correlate
its events with an identical client session ID. Never set it globally.

The supervisor observes clean-baseline context, proof attempts, source graph preparation, the
exact staged tree validated by the commit gate, execution and queue receipts, reported product
acceptance, coordinating graph registration and the exact saved journal record. Registered product
commits must carry a seal for their parent and staged tree. A passed save observation includes
the journal Git revision and Dolt checkpoint. A pre-push observation reports the gate decision
before any remote transfer. For Workflow 4, the report also flags missing test efficacy, missing
primary-model review, and a review accepted before the graph-verified test on the same revision.
The product gate verifies every required receipt independently of the monitor.

Trusted Codex and Claude hooks require the editing session to have passed `start` and then its
latest plan attempt for that checkout and exact revision. The hook checks the selected task's proof
receipt against the observed receipt hash, current branch, and live scoped journal inputs. A new
session begins its own plan cycle. When the hook cannot establish authorization, including when
host-state data cannot be read, it declines the managed edit. Session hooks make the concrete
remediation available to the agent and user. Periodic Git inspection finds out-of-band changes visible in the checkout,
even when the agent did not run an AGPK command. The scanner inspects at most 100 changes from its
enrollment baseline and reports an explicit history gap beyond that limit. Review older revisions
against their saved evidence. This supervision has the authority and visibility of the local
account and the instrumented client. A transient change reverted between scans or a modified hook
can evade observation. Unregistered or untrusted clients supply no chat events.

For controlled teardown of an isolated test, run `architecture-supervisor.py stop --host-state
<isolated-directory>` and wait for that process to exit before deleting the test directory.
By default this command stops the shared account-wide supervisor until the next enrolled client
or product requests it. Reports are local operational evidence. Save durable, reviewed project
facts through the existing journal workflow.
