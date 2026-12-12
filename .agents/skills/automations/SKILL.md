---
name: automations
description: Use when changing automation triggers, actions, schedules, handlers, event signaling, or automation UI/API.
---

# Automations

Engine modules are in `core/automation/`: `signals.py`, `schedule.py`, `api.py`, `blocks.py`, and `handlers/`. Routes are in `api/automations.py`, UI in `webui/src/features/automations/`, tests in `tests/automation/`. Trace trigger → event/profile context → schedule/eligibility → handler registration → execution/progress/result.

Register handlers through the existing registry and use shared pause, access, profile-scope, retry, and progress helpers. Runs may be scheduled or user-started; prevent duplicate work and make failures visible. Respect feature availability and download permissions. Notifications should use the shared retrying outbox. Keep manual and scheduled behavior aligned; narrowly scope and test any bypass.

Test registration, trigger/schedule, profile context, manual/disabled behavior, errors, retry, and duplicate execution. Use fakes, not live services.
