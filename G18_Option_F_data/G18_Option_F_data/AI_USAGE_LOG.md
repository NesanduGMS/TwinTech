# AI-usage log

Group 18 (TwinTech) · CS4473 Assignment 2 · Option F

Tool: Claude Code (Anthropic), model Claude Opus 5.5, run in VS Code on the project folder.
The dates and outputs below come from the Claude Code session records for this project.

## Log

| Date (2026) | Purpose | What the AI produced | How we used it |
|---|---|---|---|
| 17 Nov | Build the measurement app described in our proposal | The whole Android project in `source_code/android-app/`: all 11 Kotlin files, the manifest, layouts, resources and Gradle files. It also installed the Android SDK and Gradle and built the debug APK. | This is our prototype. |
| 17 Nov | Probe server | `source_code/probe-server/probe_server.py` | Server for the latency and download probes. |
| 17 Nov | Redesign the app's screen | New `activity_main.xml`, list-item layouts, drawables, colours and themes; new `SignalBarsView.kt`; changes to `MainActivity.kt` | Used in the app. |
| 17 Nov to 1 Dec | Analysis script | `analysis/analyze.py`: per-checkpoint tables, peak vs off-peak, correlations and scatter plots, phone comparison, weak-spot map, drop events and recovery time, timelines, run inventory, server cross-check | Produces every table and figure in `results/`. |
| 1 Dec | Documentation | Project README and the README for the simulated data | Basis for this package's READMEs. |
| 2 Dec | Assemble this data package | The package layout, `README.md` and this log; checked that `raw_data/` and `results/` reproduce from the scripts | This package. |

## Code written with AI

| File | Tool |
|---|---|
| `source_code/android-app/app/src/main/java/com/twintech/netprobe/` (all 11 `.kt` files) | Claude Code |
| `source_code/android-app/app/src/main/res/` (all layouts, drawables, values), `AndroidManifest.xml` | Claude Code |
| `source_code/android-app/` Gradle files (`build.gradle.kts`, `settings.gradle.kts`, `gradle.properties`; wrapper generated with `gradle wrapper`) | Claude Code |
| `source_code/probe-server/probe_server.py` | Claude Code |