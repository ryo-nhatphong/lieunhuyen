# Single-window workspace refactor

## Scope and acceptance
- Exactly one desktop QMainWindow; repeated launch forwards to the existing instance.
- Fixed web tab bar with add, switch, close; tabs keyed by UUID and activeTabId.
- Each tab retains its own view documents and state while hidden; no reload on switch.
- HTTP requests and queued jobs carry tabId; close cancels only that owner and rejects late work.
- Project editing copies and settings are scoped to the workspace; original library files retained.
- Verify with behavioral Node tests, HTTP concurrency/cancel tests, real Qt navigation and existing regressions.
- Preserve existing Bilibili/Gemini/merge changes. Release v3.1 follows the user request after cancellation verification.

## Implementation log
2026-12-05: Local qwen3:14b received a bounded TabStore spec and executable acceptance criteria.
Initial output empty. Two corrective attempts still failed complete(a, job, value) and closing-tab activation requirements.
Actual Node assertion: false !== true. Coordinator fallback authorized by AGENTS section 3 / MASTER article 7.
No protected governance or handoff files modified.

2026-12-05: TTS calls now run in owned child processes; cancellation terminates their process trees and skips queued cues. Render subprocesses, silent progress streams, audio preparation and final copy are cancellable. Partial new outputs are removed. Completed cues remain saved. Local implementation fallback above also applies to this follow-up.
