#!/usr/bin/env python3
"""
fix_hallucination_v9_5.py
Fixes both root causes shown in the v9.5 on-device test screenshots:
1. Empty-prompt hallucination on normal chat ("what is your name" -> "decided against sending it"):
   When `processOfflineQuery` returned `hasAnyTopics = false` (`promptFor3B = ""`),
   `AssistantViewModel.kt` assigned `offlineGroundedPrompt = ""` (non-null empty string),
   sending an empty prompt to the 3B model instead of the user's message.
2. False-positive knowledge & WHO badge ("actually I love to play free fire" -> Thermal Burns):
   Splitting multi-word aliases like "fire injury" indexed standalone "fire" at +10 (>=10 threshold).
   Splits title vs. alias-token indexing (+15 title, +6 split-alias, +30 exact word-boundary alias,
   >=15 threshold), refines burn aliases, and auto-migrates old starter JSON on upgrade.
3. Rebuilds Local Assistant v9.5.apk via ./gradlew assembleDebug.
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path("/home/navin/my-llm-poc/LocalAssistant")
APP_DIR = PROJECT_ROOT / "app"
JAVA_PKG_DIR = APP_DIR / "src" / "main" / "java" / "com" / "example" / "localassistant"
ENGINE_PATH = JAVA_PKG_DIR / "knowledge" / "OfflineKnowledgeEngine.kt"
VM_PATH = JAVA_PKG_DIR / "AssistantViewModel.kt"
APK_OUTPUT_DIR = APP_DIR / "build" / "outputs" / "apk" / "debug"
TARGET_APK_NAME = "Local Assistant v9.5.apk"


def fix_viewmodel_empty_prompt_bug() -> None:
    if not VM_PATH.exists():
        print(f"[ERROR] Not found: {VM_PATH}")
        sys.exit(1)

    lines = VM_PATH.read_text(encoding="utf-8").splitlines()
    target_idx = next(
        (i for i, l in enumerate(lines) if "processOfflineQuery(" in l and "turnResult" in l),
        -1,
    )
    if target_idx == -1:
        print("[ERROR] Could not find turnResult = processOfflineQuery(...) in AssistantViewModel.kt")
        sys.exit(1)

    print(f"[1/3] Found turnResult at AssistantViewModel.kt:{target_idx + 1}")
    window_end = min(len(lines), target_idx + 30)
    patched = False

    for j in range(target_idx + 1, window_end):
        if "offlineGroundedPrompt" in lines[j] and "promptFor3B" in lines[j]:
            for k in range(j - 1, max(target_idx, j - 4), -1):
                if re.search(r"\}\s*else\s*\{", lines[k]):
                    old_line = lines[k]
                    lines[k] = re.sub(
                        r"\}\s*else\s*\{",
                        "} else if (turnResult.hasAnyTopics && turnResult.promptFor3B.isNotBlank()) {",
                        lines[k],
                        count=1,
                    )
                    print(f"      Patched line {k + 1}:")
                    print(f"      - {old_line.strip()}")
                    print(f"      + {lines[k].strip()}")
                    patched = True
                    break
            if not patched:
                indent = re.match(r"^(\s*)", lines[j]).group(1)
                lines[j] = f"{indent}if (turnResult.hasAnyTopics && turnResult.promptFor3B.isNotBlank()) {lines[j].strip()}"
                print(f"      Guarded line {j + 1}: {lines[j].strip()}")
                patched = True
            break

    updated_text = "\n".join(lines)
    updated_text, blank_guards = re.subn(
        r"\bofflineGroundedPrompt\s*\?:\s*prompt\b",
        "offlineGroundedPrompt?.takeIf { it.isNotBlank() } ?: prompt",
        updated_text,
    )
    if blank_guards > 0:
        print(f"      Added `.takeIf {{ it.isNotBlank() }}` guard on {blank_guards} prompt fallback(s)")

    VM_PATH.write_text(updated_text + "\n", encoding="utf-8")


def upgrade_engine_retrieval_precision() -> None:
    if not ENGINE_PATH.exists():
        print(f"[ERROR] Not found: {ENGINE_PATH}")
        sys.exit(1)

    text = ENGINE_PATH.read_text(encoding="utf-8")

    # 1. Refine starter burn aliases so "Free Fire" never matches thermal burns
    text = text.replace(
        '"burn", "burns", "scald", "fire injury", "hot water burn"',
        '"burn", "burns", "thermal burn", "scald", "burn injury", "flame burn", "hot water burn"',
    )

    # 2. Auto-migrate old starter JSON on tablet if upgrading over previous v9.5 install
    old_init = """        if (getInstalledVersions().isEmpty()) {
            installStarterDomainRecords(null)
        }"""
    new_init = """        val oldStarter = File(packsDir, "starter_medical_first_aid.json")
        if (getInstalledVersions().isEmpty() || (oldStarter.exists() && oldStarter.readText().contains("fire injury"))) {
            installStarterDomainRecords(null)
        }"""
    if old_init in text:
        text = text.replace(old_init, new_init, 1)

    # 3. Separate titleIndex (+15) from split multi-word aliasTokenIndex (+6), threshold >= 15
    text = text.replace(
        "    private val topicIndex = mutableMapOf<String, MutableList<KnowledgeRecord>>()",
        "    private val titleIndex = mutableMapOf<String, MutableList<KnowledgeRecord>>()\n"
        "    private val aliasTokenIndex = mutableMapOf<String, MutableList<KnowledgeRecord>>()",
        1,
    )
    text = text.replace(
        "        allRecords.clear()\n        topicIndex.clear()",
        "        allRecords.clear()\n        titleIndex.clear()\n        aliasTokenIndex.clear()",
        1,
    )

    old_key_loop = """                    val keys = mutableSetOf<String>()
                    keys.addAll(tokenize(rec.title))
                    rec.aliases.forEach { keys.addAll(tokenize(it)) }
                    for (k in keys) {
                        topicIndex.getOrPut(k) { mutableListOf() }.add(rec)
                    }"""
    new_key_loop = """                    val titleKeys = tokenize(rec.title)
                    for (k in titleKeys) {
                        titleIndex.getOrPut(k) { mutableListOf() }.add(rec)
                    }
                    val aliasKeys = mutableSetOf<String>()
                    rec.aliases.forEach { aliasKeys.addAll(tokenize(it)) }
                    aliasKeys.removeAll(titleKeys)
                    for (k in aliasKeys) {
                        aliasTokenIndex.getOrPut(k) { mutableListOf() }.add(rec)
                    }"""
    if old_key_loop in text:
        text = text.replace(old_key_loop, new_key_loop, 1)

    old_query_fn_pattern = re.compile(
        r"fun processOfflineQuery\(query: String, activeModelParamsB: Double = 3\.0\): GroundedTurnResult \{.*?\n    \}\n\n    fun processOfflineQuery\(query: String, isSmallModel: Boolean\)",
        flags=re.DOTALL,
    )

    new_query_fn = """fun processOfflineQuery(query: String, activeModelParamsB: Double = 3.0): GroundedTurnResult {
        val queryTokens = tokenize(query)
        val normalizedQuery = query.lowercase(Locale.US).trim()
        if (queryTokens.isEmpty() || allRecords.isEmpty()) {
            return GroundedTurnResult(hasAnyTopics = false)
        }

        val scoreMap = mutableMapOf<KnowledgeRecord, Int>()

        for (token in queryTokens) {
            titleIndex[token]?.forEach { rec ->
                scoreMap[rec] = (scoreMap[rec] ?: 0) + 15
            }
            aliasTokenIndex[token]?.forEach { rec ->
                scoreMap[rec] = (scoreMap[rec] ?: 0) + 6
            }
        }

        for (rec in allRecords) {
            for (alias in rec.aliases) {
                val cleanAlias = alias.trim().lowercase(Locale.US)
                if (cleanAlias.length >= 3) {
                    val boundaryRegex = Regex("\\\\b" + Regex.escape(cleanAlias) + "\\\\b")
                    if (boundaryRegex.containsMatchIn(normalizedQuery)) {
                        scoreMap[rec] = (scoreMap[rec] ?: 0) + 30
                    }
                }
            }
        }

        val ranked = scoreMap.entries
            .filter { it.value >= 15 }
            .sortedByDescending { it.value }
            .map { it.key }

        if (ranked.isEmpty()) {
            return GroundedTurnResult(hasAnyTopics = false)
        }

        val primaryDomain = ranked.first().domain
        val primaryMatches = ranked.filter { it.domain == primaryDomain }.take(2)
        val crossDomains = ranked.map { it.domain }.distinct().filter { it != primaryDomain }

        val sb = StringBuilder()
        sb.appendLine("[OFFLINE VERIFIED KNOWLEDGE - DOMAIN: $primaryDomain]")
        for (rec in primaryMatches) {
            sb.appendLine("Topic: ${rec.title}")
            sb.appendLine("Summary: ${rec.summary}")
            if (rec.paragraphs.isNotEmpty()) {
                sb.appendLine("Details: ${rec.paragraphs.joinToString(" ").take(500)}")
            }
            sb.appendLine("---")
        }
        sb.appendLine("Answer clearly using the verified offline facts above.")
        sb.appendLine("User Question: $query")

        val deterministicSources = primaryMatches
            .flatMap { it.sources }
            .distinctBy { "${it.organization}|${it.title}|${it.url}" }

        val directMsg = if (activeModelParamsB < 2.0) {
            buildString {
                for (rec in primaryMatches) {
                    appendLine("**${rec.title}** ($primaryDomain)")
                    appendLine(rec.summary)
                    if (rec.paragraphs.isNotEmpty()) {
                        appendLine(rec.paragraphs.take(2).joinToString("\\n"))
                    }
                    appendLine()
                }
            }.trim()
        } else {
            null
        }

        return GroundedTurnResult(
            hasAnyTopics = true,
            primaryDomain = primaryDomain,
            directUiMessage = directMsg,
            promptFor3B = sb.toString().trim(),
            deterministicSources = deterministicSources,
            pendingBranchChips = crossDomains,
            matchedRecords = primaryMatches
        )
    }

    fun processOfflineQuery(query: String, isSmallModel: Boolean)"""

    text, replaced_count = old_query_fn_pattern.subn(new_query_fn, text, count=1)
    if replaced_count != 1:
        print("[ERROR] Failed to replace processOfflineQuery in OfflineKnowledgeEngine.kt")
        sys.exit(1)

    old_stop = """        private val STOP_WORDS = setOf(
            "the", "and", "for", "with", "what", "how", "why", "when", "where",
            "is", "are", "was", "were", "can", "you", "tell", "me", "about", "in", "on", "of", "to"
        )"""
    new_stop = """        private val STOP_WORDS = setOf(
            "the", "and", "for", "with", "what", "how", "why", "when", "where",
            "is", "are", "was", "were", "can", "you", "tell", "me", "about", "in", "on", "of", "to",
            "first", "aid", "laws", "law", "control", "therapy", "severe", "external", "basic", "core"
        )"""
    if old_stop in text:
        text = text.replace(old_stop, new_stop, 1)

    ENGINE_PATH.write_text(text, encoding="utf-8")
    print("[2/3] Upgraded OfflineKnowledgeEngine.kt retrieval precision & auto-migration")


def main() -> None:
    if not PROJECT_ROOT.exists():
        print(f"[ERROR] Project directory not found: {PROJECT_ROOT}")
        sys.exit(1)

    fix_viewmodel_empty_prompt_bug()
    upgrade_engine_retrieval_precision()

    gradlew = PROJECT_ROOT / "gradlew"
    os.chmod(gradlew, 0o755)
    print("[3/3] Running ./gradlew assembleDebug ...")
    proc = subprocess.run(["./gradlew", "assembleDebug"], cwd=str(PROJECT_ROOT), check=False)
    if proc.returncode != 0:
        print("\n[ERROR] Gradle build failed. Check output above.")
        sys.exit(proc.returncode)

    built_apk = APK_OUTPUT_DIR / TARGET_APK_NAME
    if not built_apk.exists():
        fallback_apks = list(APK_OUTPUT_DIR.glob("*.apk"))
        if fallback_apks:
            shutil.copy2(fallback_apks[0], built_apk)

    if built_apk.exists():
        size_mb = built_apk.stat().st_size / (1024 * 1024)
        sha = hashlib.sha256(built_apk.read_bytes()).hexdigest()
        print("\n============================================================")
        print(f"SUCCESS! Built: {built_apk}")
        print(f"Size   : {size_mb:.2f} MB")
        print(f"SHA-256: {sha}")
        print("Ready to transfer to your tablet via Termius SFTP!")
        print("============================================================")


if __name__ == "__main__":
    main()
