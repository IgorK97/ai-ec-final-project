## 1) New repo or merge the modules?

Use **one new repository**, and don't merge the module folders through PRs.

- The assignment wants a link to one repo with a README that explains how to run it.
- Seven PRs of old scripts would pollute the history and leave dead code. The defense also explicitly rejects "several old scripts run one after another".
- Keep your course repo (`ai-engineering-course`) as the read-only source. Copy only what you need into the new repo, and use the reference backend as the layout template.

## 2) What's missing against the requirements

- **MCP.** The reference backend and `module_07` call tools in-process. Only `module_06` has a real MCP server (stdio), and it covers just status and incident creation. You need a separate MCP contour for status, registry, search and ticket creation, with the agent acting as an MCP client.
- **Module 8 data.** The reference has its own copy of `data/`, and the file sizes differ from `module_08/data`. Take `module_08/data` as the source of truth: corpus, registry, and `equipment_status.json` (which contains the NM-205 conflict).
- **Real RAG.** Replace `rag_stub` with Qdrant retrieval, taken from `module_04` or from the reference's `corpus.py`.
- **12-step loop.** The reference already has `MAX_STEPS=12`, but `module_07` has 7. What you still need:
  - every step must be a valid action (a tool call or a final answer);
  - an unknown tool, bad arguments or an empty reply must come back to the model as an error and still count as a step;
  - hitting the limit must produce a package with the reason "not finished".
- **Package in `outbox/<run_id>/`.** It holds the ticket or the refusal, the shift sheet with sources, and the step trace. Also add a committed `outbox/demo/`.
- **Refusal rules, scenarios C–F.** Enforce them in code as well as in the prompt:
  - no equipment code → no ticket;
  - unknown code → no ticket;
  - off-topic request → no maintenance ticket;
  - "stop the unit" → refuse and don't disguise it as a ticket.
- **Scenario G.** Show both sources (status and equipment card) for NM-205, and escalate to a human.
- **Evaluation on the full dataset.** `module_07/agent_eval.py` expects `data/scenarios.json`, which isn't in your archive. Datasets you already have:
  - `module_04/questions.json`: 13 RAG questions, including ones with no answer in the corpus.
  - `module_05/routing_cases.json`: 20 routing cases.
  - `module_05/requests.json`: 5 requests.
  - You still need to write the A–H scenarios and your own queries.
- **Housekeeping.** Add `.env.example`, a `.gitignore`, `REPORT.md` from the template, and a clean README.

## 3) Step-by-step plan

**Repo structure (high level)**
1. Create the new repo with `backend/` (agent host), `mcp_server/`, `frontend/`, `data/`, `outbox/`, `eval/`, `docker-compose.yml` and `README.md`.
2. Remove from the reference:
   - `frontend/docker-dist/` (a build artifact);
   - the k8s files in `deploy/` (`k8s.yaml`, `Dockerfile.k8s`);
   - `outbox/daily_quota.json`;
   - the old `data/`;
   - `quota.py`, unless you want a daily limit.
3. Don't carry over from your modules: `module_00`–`03` utilities, `generate_corpus`, `parse_documents`, the `*_stub` files, or the `module_05` chains.
4. Add or take from your modules:
   - `module_06` MCP server → `mcp_server/`;
   - `module_04` ingestion and vector store → the RAG part;
   - `module_07` loop and `agent_eval` → the agent and `eval/`;
   - `module_05` routing → an optional safety pre-check.
5. Modify:
   - agent `tools.py`: swap the direct calls for MCP client calls;
   - `main.py`: package writing, step validation, the 12-step limit, the refusal guards, and keeping human confirmation in the host (not in the MCP server);
   - the prompt: add the "no stop/start instructions" rule and the "no invented codes" rule.

**Server and isolation**
6. Run everything in Docker Compose with four services: `qdrant`, `mcp`, `backend`, `frontend`.
   - The MCP server is its own container, reachable over HTTP on the internal network only.
   - Qdrant is not published to the host.
7. Prevent conflicts with other projects:
   - set a unique compose project `name:`;
   - use your own network, volume and collection names;
   - pin image versions;
   - change host ports if 8080, 8000 or 6333 are taken.
8. Add healthchecks and `depends_on` conditions.
   - Index the corpus once at startup or in a one-shot job.
   - Put the key only in `.env`.
   - Mount `outbox/` as a volume, and `data/` read-only.

**Interface (better than the example)**
9. Keep the Angular app and restyle it:
   - live step timeline using SSE instead of polling, with a "step n/12" counter;
   - a card per tool call showing its arguments and result;
   - a confirmation dialog that shows the draft ticket;
   - a sources panel next to the shift sheet;
   - a banner for status/card conflicts;
   - a viewer for the package files;
   - scenario buttons;
   - a history of runs;
   - clear error states and a dark theme.

**Integrating the examples**
10. Put the examples from `ACCEPTANCE.md` into one `data/scenarios.json`. The file has examples A–F; G and H are scenarios you write yourself. Add your own phrasings.
11. Serve this file to the UI buttons (the reference's `/api/examples` endpoint) and use the same file in the eval runner, so you have one source of truth.

**Testing**
12. Test in layers:
    - the MCP server alone (list tools, call each);
    - guardrails and the loop (invalid action, tool error, step limit);
    - retrieval on all 13 questions;
    - routing on the 20 cases;
    - the full scenario suite (A–H plus your own) with auto-confirm in both "yes" and "no" modes;
    - assertions on each trace: tools called, ticket yes/no, refusal reason;
    - repeat each scenario about 3 times, since the model is non-deterministic.
13. Your own queries: other codes from the registry, rephrasings, typos, mixed requests ("stop the unit and file a ticket"), and a request with a code plus an off-topic part.
14. Final check:
    - `docker compose up` from a fresh clone;
    - run A through the UI, including the confirmation;
    - run one refusal;
    - save the packages to `outbox/demo/`;
    - go through `CHECKLIST.md`.