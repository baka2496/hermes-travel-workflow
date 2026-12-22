# Hermes Travel Workflow

🌐 **English** | [繁體中文](README.zh-TW.md)

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![Node.js](https://img.shields.io/badge/Node.js-24+-339933?logo=nodedotjs&logoColor=white)
![Hermes Agent](https://img.shields.io/badge/Hermes_Agent-0.23.0-6366F1)
![Telegram Bot](https://img.shields.io/badge/Telegram-Mobile_Trip_Cards-26A5E4?logo=telegram&logoColor=white)

> **Connect three specialized Hermes Agent roles to scan flight deals in the background, look up hotels on request, cross-check your rolling 12-month calendar, build deterministic Telegram trip cards, and automate pre-trip reminders — while keeping every booking decision in human hands.**

![Hermes Travel Workflow System Architecture](docs/overview.png)

## What Problem Does This Solve?

Planning trips manually means refreshing fare trackers, comparing hotel rates, verifying calendar conflicts, and remembering free-cancellation deadlines. This repository bundles the **Trip Bot scanner**, **three Hermes profiles**, **Kanban handoff**, **cron schedules**, **self-grading exam suite**, and **clean data templates** into one automated workflow:

| Capability | How It Works |
| --- | --- |
| **Background Fare Scanning** | `Trip Agent` checks every 15 minutes which regions are due, refreshes each region's fares about every 6 hours into local SQLite, and sends each new flight deal once. Hotels are looked up when you ask; only a hotel you chose to watch is re-checked in the background. |
| **Rolling 12-Month Calendar Check** | `Schedule Manager` tracks full available trip windows (separating assignment deadlines from blocked travel time) and optionally pushes a ready-to-go weekend day trip every Thursday evening. |
| **Deterministic Pricing & Mobile Cards** | Proposals run through `travel.py` (`travel.py local` outputs 3 directly bookable domestic plans; `travel.py overseas` builds flight+hotel cards with airline times, room types, and clickable links) — preventing LLM price hallucinations. |
| **Closed-Loop Pre-Trip Reminders** | Bookings, payments, changes, and cancellations are always confirmed by the owner. Once confirmed, `trip-reminders.py` schedules alerts **24 hours before free cancellation ends**, **the night before departure**, and **1 hour before departure**. |
| **Real-Message Exam Suite & Issue Auto-Fixer** | Replays historical owner messages to score bot outputs automatically after rule edits, and supports automated GitHub Issue reproduction, testing, and PR creation for owner review. |

## Architecture & Agent Roles

```mermaid
flowchart TB
    subgraph S1["1. Deterministic Engine (Pricing, Scanning & Formatting)"]
        engine["travel.py Unified CLI<br/>overseas flight+hotel · local 3 plans · detail · remind"]
        scanner["Trip Bot Scanner<br/>Background fare scans · hotels on request"]
        sched["Schedule Manager<br/>Rolling 12-month calendar & slot verification"]
    end

    cmd["Travel Commander (Thin Orchestrator)<br/>Parse intent · Call travel.py · Deliver verbatim"]

    subgraph S2["2. Delivery & Pre-Trip Loop"]
        direction LR
        out["Telegram Mobile Cards<br/>Flights, room types & clickable links"] --> owner["Owner Decision<br/>Booking & Payment"] --> remind["Auto Pre-Trip Reminders<br/>24h cancel · Eve list · 1h nav"]
    end

    scanner --> engine
    sched <-->|"Verify / Calendar"| cmd
    engine --> cmd
    cmd --> S2
```

| Hermes Profile | Telegram Display Name | Responsibility |
| --- | --- | --- |
| `trip` | Trip Agent | Scans flights in the background and looks up lodging rates on request |
| `travel-commander` | Travel Commander | Integrates dates, total trip budgets, and candidate proposals |
| `schedule-manager` | Schedule Manager | Maintains the rolling 12-month schedule and verifies open travel windows |

*(Legacy installations using `project-manager` and `us-market` profile IDs can retain them or reinstall into a fresh `HERMES_HOME`. Profiles coordinate via Hermes's native `command-center` Kanban board: specialists attach verifiable results and Travel Commander closes cards after review.)*

## Installation on Windows

Requires **Hermes CLI** (validated on `0.23.0`), **Git**, **Node.js 24+**, **npm**, and **Python 3.11+**. Choose a dedicated `HERMES_HOME` outside your Git checkout:

```powershell
git clone https://github.com/baka2496/hermes-travel-workflow.git
Set-Location hermes-travel-workflow
npm --prefix scanner ci --ignore-scripts
npm --prefix scanner exec -- playwright install chromium

$workflowRoot = Join-Path $env:LOCALAPPDATA "hermes-travel-workflow"
py -3 .\setup.py install --root "$workflowRoot"
$env:HERMES_HOME = $workflowRoot

hermes profile list
hermes kanban --board command-center list
hermes -p trip cron list --all
hermes -p travel-commander cron list --all
```

Installation creates three paused cron jobs delivering to local Hermes logs by default. Configure model credentials in `HERMES_HOME`, and when ready to route digests and alerts to Telegram, run `py -3 .\setup.py delivery telegram --root "$workflowRoot"` (or pass `--deliver telegram` on initial install) with an authorized Telegram Bot and `home_channel` on `travel-commander`.

Each profile is configured to reset sessions on the first message after `04:00` daily (`session_reset`; on Hermes 0.21+, install and enable `hermes-session-reset-policy`). Long-term preferences (party size, departure airport, no shared bathrooms, etc.) persist in Hermes `memory`, while pending inline-button questions carry across resets via `pending_question` in `opportunities.json`. See [Hermes Cron Docs](https://hermes-agent.nousresearch.com/docs/user-guide/features/cron).

## First Run & Schedules

```powershell
py -3 "$env:HERMES_HOME/profiles/trip/scripts/scan-trip.py" add-region Japan 日本
py -3 "$env:HERMES_HOME/profiles/trip/scripts/scan-trip.py" regions

py -3 .\setup.py resume --root "$workflowRoot"
```

1. Register target regions with `Trip Agent` (`add-region` sets up Taipei-origin monitoring).
2. Have `Schedule Manager` import your calendar / ICS and record its coverage range.
3. Give `Travel Commander` your budget, party size, trip duration, and destination rules.
4. Start the Hermes gateway covering all three profiles, then run `setup.py resume` (or `setup.py pause` to pause all three).

| Cron Job | Taipei Time | Purpose |
| --- | --- | --- |
| `travel-workflow/scanner` | Every 15 min | Rescans the regions that are due (each about every 6 hours) and updates local SQLite fares |
| `travel-workflow/weekly` | Mon 09:00 | Summarizes active opportunities, pending verifications, and missing inputs |
| `travel-workflow/alerts` | Every 15 min | Sends each new flight deal once, listing calendar conflicts and marking an unknown budget or calendar as unconfirmed; reports once when scans have stopped for 24 hours |
| `travel-workflow/weekend` *(optional)* | Thu 20:00 | Checks weekend calendar gaps and weather to propose a complete day trip (`setup.py enable-weekend`) |

A missing budget or calendar never silences an alert. The background scans fares, plus any hotel you chose to watch; a hotel list is looked up when someone asks for it (a minute or two), and each Google block in a row doubles the pause before the next scan, up to a day. Observed fares may differ from live checkout pricing — always re-verify before booking. Archive expired opportunities with `archive-opportunities.py`.

## Verification, Upgrades & Migration

```powershell
npm --prefix scanner test
npm --prefix scanner run typecheck
py -3 -m unittest discover -s tests
py -3 "$env:HERMES_HOME/profiles/travel-commander/scripts/travel-scout.py" --snapshot
py -3 .\setup.py check --root "$workflowRoot"
```

- **`setup.py check`**: Read-only health check reporting cron state, delivery targets, missing scanner dependencies, consecutive failures, and running alerts that cannot read the scanner's data. Exits `1` on issues. GitHub Actions (`.github/workflows/test.yml`) runs scanner tests, TypeScript checks, and Python unit tests on every push and PR.
- **`setup.py sync-live` / `live-souls`**: Syncs scripts (including `travel.py`), plugins, and `{{INCLUDE:roles/_shared/...}}`-composed `SOUL.md` files into live profiles without touching private `SOUL.head.md` or user data.
- **`setup.py upgrade`**: Safely updates unmodified role prompts, scripts, and plugins while preserving your calendar, preferences, and opportunities (stops on hand-edited conflicts unless `--force` is passed). Use `setup.py delivery local|telegram` to switch delivery channels.
- **Migration**: Install into a fresh `HERMES_HOME` and transfer `shared/annual-schedule/calendar.json` plus `preferences.json` and `opportunities.json` under `shared/travel-workflow/` after verifying schemas.

## Automated Exam Suite

`exam/questions.json` stores anonymized real owner prompts (with relative date placeholders like `{週六}` resolved to the upcoming weekend). Run `py -3 .\tools\exam.py run` (or `--only <id>`, `list`) to grade the live bot against strict criteria: 3 directly bookable plans built via `format-plan.py`, passing mobile-width layout checks, zero fabricated budgets, and clarifying mismatched dates first. Any changes made to `opportunities.json` / `preferences.json` during testing are automatically restored afterward, and scorecards are saved under `<HERMES_HOME>/shared/travel-workflow/exam-results/`.

## Automated Issue Fixer

Opening a GitHub Issue describing a bug lets an agent reproduce the issue, implement a fix with tests, pass the full suite, and open a PR (`agent/issue-<number>`) for human review (never auto-merged):

- Processes only issues and comments authored by the repository owner (one at a time, oldest first).
- Labels blocked issues `agent-blocked` until clarified; add `manual` to opt an issue out.
- CI blocks agent PRs that modify code without tests or touch `.github/`, `tools/fix-queue.py`, or `.claude/skills/fix-issue/`.
- See `.claude/skills/fix-issue/SKILL.md` and `py -3 tools/fix-queue.py next`.

## Scanner Provenance

`scanner/` incorporates the Trip Bot scanner runtime and tests (originally from commit `baf9dfee219f396b83b6face4b085ee995d15530`; the standalone `baka9881/trip-bot` repo was retired). Full provenance and changes are documented in [scanner/PROVENANCE.md](scanner/PROVENANCE.md).
