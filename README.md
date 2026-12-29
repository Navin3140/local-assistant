# Local Assistant

An offline-first Android AI assistant built for running local **3B+ parameter language models** on mobile devices, paired with a verified **Offline Knowledge Vault** and automated Over-The-Air (OTA) pack updates.

## Key Features
- **Offline Knowledge Vault (`Medical` & `Engineering`)**: Curated, source-cited reference records (WHO, ICMR, OpenStax, IEEE/IEC, ISO) bundled locally so critical answers don't require internet connectivity.
- **Hardware & Storage Gating**: Unlocks optional offline packs only when a 3B+ model is active and sufficient free storage headroom (`Model Size + 1.5 GB` buffer) is available.
- **Deterministic Citations & Disclaimers**: Source organizations, URLs, and disclaimers are rendered directly by the Android UI instead of relying on the LLM, preventing fabricated references.
- **In-RAM Retrieval & Cross-Domain Staging**: Fast in-memory token and word-boundary alias matching with interactive branch chips when a query spans multiple domains.
- **SHA-256 Verified OTA Updates**: Decouples knowledge pack updates from APK releases using versioned `.zip` archives and a lightweight `manifest.json` built via GitHub Actions.

## What's Fixed in v9.5
- **Empty-Prompt Hallucination Guard (`AssistantViewModel.kt`)**: Prevented non-matching chat messages from sending an empty `offlineGroundedPrompt` (`""`) to the local 3B model; non-matches now cleanly fall back to the user's original prompt.
- **Retrieval Precision (`OfflineKnowledgeEngine.kt`)**: Separated `titleIndex` weighting from split multi-word `aliasTokenIndex` matches, added word-boundary regex checks, and tightened scoring thresholds to stop false-positive triggers (such as `"free fire"` matching thermal burn records).
- **Starter Pack Auto-Migration**: Added automatic detection to refresh older starter JSON records on upgrade.

## Repository Contents
- `fix_hallucination_v9_5.py` — Patch & rebuild script for the v9.5 `AssistantViewModel.kt` and `OfflineKnowledgeEngine.kt` fixes (builds `Local Assistant v9.5.apk` via `./gradlew assembleDebug`).
- `pack_factory/` — OTA pack builder and starter JSON knowledge records *(if uploaded)*.
- `.github/workflows/` — Automated GitHub Actions pipeline for building and publishing OTA packs *(if uploaded)*.

## Build & Run
```bash
# Apply v9.5 patch and build debug APK
python3 fix_hallucination_v9_5.py
