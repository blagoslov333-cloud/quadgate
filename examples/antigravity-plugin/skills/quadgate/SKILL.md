---
name: quadgate
description: Inspect, diagnose, calibrate, and operate the QuadGate 4-Gate discriminative control plane daemon, Decision 1 classifier telemetry, and Antigravity/Swarm gating hooks.
---

# QuadGate Control Plane

Use this skill when the user asks to check QuadGate health, inspect live gate stats, verify Swarm model routing (`Gate 3`), troubleshoot a blocked tool call (`Gate 2`), or recalibrate drivers.

## Quick Diagnostics

Run these CLI commands with `run_command`:

```powershell
# Live daemon health, active driver (`decision1` vs fallback), and port
python -m quadgate.cli status --json

# Live request counts, p50 latency, self-healing state, and verdict breakdown
python -m quadgate.cli stats --json

# Full loopback doctor check (<10ms health target + sample Gate 1 eval)
python -m quadgate.cli doctor --json
```

If the daemon is stopped, start it cleanly with your global config:

```powershell
python -m quadgate.cli daemon start --json
```

## Configuration & Data Locations

- Global runtime config: `~/.quadgate/config.toml`
- Live daemon state & auth token: `~/.quadgate/daemon.json`, `~/.quadgate/run.token`
- Active Decision 1 API key env var: `DECISION1_API_KEY` (with automatic fallback to `onnx_local` / `zero_dep` on Tier-1 air-gapped workspaces or offline mode)

## MCP Tools (`quadgate-kernel`)

When enabled, use:
- `quadgate_context_sieve`: Test Pass-0 retrieval & Turn-1 tail hints on a prompt
- `quadgate_verify_mutation`: Pre-flight check a proposed edit, command, or Swarm worker spawn
- `quadgate_audit_completion`: Run Gate 4 syntax/completeness oracle audit before finalizing

<!-- PENTAGEM_BRIDGE_START -->
## PentaGem (AI5) Bridge (`$0` Zero-TCP Integration)

Load the `pentagem` skill before invoking external multimodal, research, NotebookLM, or Colab compute flows:
- **Role Routing (engineering_meta):** Route synthesis, `canvas`, `search_google`, `deep_research`, Notebook Truth Plane (`bridge_notebook_sync`), and headless Colab compute (`bridge_colab_compute`) at `$0` via `pentagem` without stealing OS focus; use `pentagem_control` for gates and health.
- **Plugin Fit (`quadgate`):** Pair PVQ-Stack specs with `pentagem_control` Double-Grill gates and `bridge_colab_compute` (`exact_tier_only=True`) for Stage-5 empirical verification.
- **Quota, Airgap & Reactive Wait:** Check `<workspace>/.trigem_assets/` first (`bridge_asset_lookup`). Honor `.pentagem.toml` Airgap Policy and fresh HITL `confirmation_token` on heavy ops (`create_video`, `create_music`, `deep_research`, `audio_overview`, `video_overview`, heavy GPU Colab); use `pentagem-cli wait --job-id <id>` (zero `schedule()` polling) and fail loudly on `AUTH_REQUIRED`/`QUOTA_COOLDOWN`/`MODEL_DOWNGRADED` with zero paid fallback.
<!-- PENTAGEM_BRIDGE_END -->
