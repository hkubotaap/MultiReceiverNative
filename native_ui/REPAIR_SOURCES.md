# Repair source validation and EDU input

2026-12-03, remaining-plan package 1 in progress: `src/repair_sources.c` reads source size/own FILETIME metadata for all three paths in one C boundary and recognizes the normal mono PCM16/8k 44-byte WAV header. Metadata is read sequentially, not as an atomic three-file snapshot. FILETIME is converted to Python integer nanoseconds without float rounding. On unsupported/error metadata, the read-only adapter uses the previous Path.stat path to preserve filename/error order. This does not replay a write.

Canonical WAV recognition is conservative: unusual chunks, extended fmt, other formats, odd lengths or inconsistent RIFF bounds request the existing wave reader. That reader still supplies all alternate-layout validation and the original exception behavior. A normal header supplies the same frame count without constructing a Python wave reader. No original WAV audio data is read or changed by this validation.

Repair EDU text now uses TextIOWrapper(UTF-8 strict, universal newlines) over the native byte reader. It retains UTF-8 BOM behavior, CR/LF/CRLF normalization, decoding errors and streaming line iteration. JSON parsing, metadata preservation/transformation and decode orchestration still remain Python; this is not completion of package 1 or of the overall migration.

Validation: exact size/nanosecond stamps including pre-1970 times and Unicode paths; no Python source-stat calls on the native path; directory/missing-file fallback and error order; canonical WAV and a JUNK-chunk WAV fallback; UTF8/emoji/newlines/BOM/invalid UTF8; default/Koeori real repair byte equality; EDU change during decoding aborts publication and keeps original WAV. Related pytest 138 passed, bundled standalone passed and CTests 20 passed. Native source test checks metadata size, canonical frames and missing-file error.

Bundled benchmark: 1000 checks of three source stamps plus canonical WAV frames took 430.423ms reference -> 232.009ms native. Actual 120-burst restoration using the same native input/output/publication took 100.401ms -> 96.628ms. Ten alternating measured samples after two warmups; outputs match. Artifact/script: `D:/ai/ambe_ai/tmp/repair_sources_20261203_v1`. These measure validation and one repair workload, not whole receiver speed.

User's ongoing instruction and halfway milestone are tracked in MIGRATION_REMAINING_PLAN.md: eight remaining packages, notify after four complete, no repeated approval prompts. Completed remains 0/8 because package 1 still contains JSON and job control. Do not count individual IO substeps as completed packages. No UI changes, live receiver restart/stop, physical audio or model changes.

Staged library: `listening_dsp_b32bd2edca600a10.dll`; selected on a new process start.

2026-12-03 update: supported JUNK/LIST/extended fmt and PCM extensible WAV layouts now use C metadata traversal; only unsupported/malformed inputs request the wave reference. See [REPAIR_WAVE_CHUNKS.md](REPAIR_WAVE_CHUNKS.md).

2026-12-03 update: repair setup/publication source evidence now has a native snapshot context; normal checks avoid Python stamp tuple conversion. See [REPAIR_SNAPSHOT.md](REPAIR_SNAPSHOT.md).
