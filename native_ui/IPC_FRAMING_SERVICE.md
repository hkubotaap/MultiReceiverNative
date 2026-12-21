# Native IPC framing and owned-child lifetime

2026-12-03: Work on remaining-plan packages 7 and 8; neither package is complete.

`ipc_framing.c` owns the receive byte buffer, big-endian four-byte length parsing, partial message state, per-message size cap and batch descriptor generation. Native framing is used by TCP client receive buffers and multiproducer receiver buffers. Socket connect/select/recv/send/backpressure and message body parsing/dispatch remain Python. Outbound framing is unchanged. Linux/older distributions without the optional manifest retain bytearray framing.

One C feed parses all complete messages in a received chunk. Python copies payloads to independently owned bytes before C commit compacts the buffer. Oversized lengths are deferred until all valid preceding messages have been delivered, matching the previous sequential loop. Empty messages remain distinct from incomplete/closed connections. Commit releases oversized native storage after large messages; no native pointers escape to consumers. The DLL is separate from listening_dsp and its loader imports no NumPy/audio code. Growth is bounded by actual input and checked for overflow; the 64MiB cap remains per message. Socket ownership and thread assumptions are unchanged.

`native_service.c` owns one process-lifetime, non-inheritable Windows Job Object and configures KILL_ON_JOB_CLOSE with native SDK structures. InitOnce serializes and caches initialization. Only an explicit child_job.assign(Popen) call passes a process handle into it. There is no close/terminate-all export; the OS closes the job handle when the owning parent terminates, matching the previous lifetime. This preserves services' descendant ownership and excludes RF servers/playback tools that were never assigned. An unsupported distribution uses the old ctypes adapter; an entered native assignment failure returns False without attempting a second backend. Process spawning, monitoring, recovery, stop logic and research-worker integration remain Python.

Validation: 3000 randomly fragmented/concatenated messages match the original bytes and order; empty messages, split prefixes, valid-before-malformed delivery, push client/receiver loopback, returned-byte lifetime, >1MiB storage release and old-DLL fallback covered. Existing nonblocking sender, exclusive port, message schema, packaging and supervisor tests pass. Actual controlled subprocess tests prove killing a dedicated test parent ends assigned service/grandchild but leaves an unassigned outsider alive. Both native and legacy Job Object paths are exercised; no running receiver process is assigned or terminated by tests. Related pytest 45 passed, 15 skipped (platform/optional-environment cases), native CTests 21 passed. Bundled framing standalone and service ABI checks passed.

Fair bundled framing benchmark: 10000 320-byte messages in <=64KiB chunks; 20 measured alternating samples after two warmups. Unmodified reference bytearray extraction algorithm: 8.600ms; native batching/copying: 7.206ms. Native retained buffer/descriptor/context storage: 78011 bytes for that workload, excluding Python ready-message objects. No sockets or JSON parsing are included. Artifact/script: `D:/ai/ambe_ai/tmp/ipc_framing_20261203_v4`. Earlier v1-v3 use the fallback helper's added native-type dispatch and are retained as intermediate measurements. Job Object assignment is startup-only, retains one kernel job handle and has no claimed throughput improvement.

Build stages both hash-named DLLs and atomic manifests under the existing native runtime folder. Distribution collection already includes the complete app tree. No external publication or UI changes. No live receiver stop/restart or physical audio output. New processes select the staged libraries.

Framing library: `ipc_framing_926ffd2c70e8529e.dll`; service library: `native_service_4cc34ced5b051831.dll`.

## 2026-12-04 The controller's display snapshot in C (Claude, package 7 step 1)

Measured first (an opt-in cProfile hook, `STD_T98_CONTROLLER_PROFILE=<file>`, and harnesses on the same code):
after the RF backend (~24% of a core) the controller is the largest Python process (6.8%). Each 0.1 s tick it
samples the 126 channel cells (`frame_from_aggregator`, 0.58 ms) and encodes the native window's snapshot
(`encode_snapshot`, 0.82 ms, 155 KB: per cell a CELL and a DETAIL record with four 256-byte texts); and every
service's once-a-second metrics summary changes the process chips, so the whole status JSON is rebuilt several
times a second (`_publish_status`, 1.61 ms).

- `_display_codec` (`native_ui/src/display_codec_py.c`, stable ABI, installed like the other modules) packs all
  cell records with the bytes `struct.pack` makes after `_validate_cell` and `_text`; other types, values
  outside those checks, long or NUL texts and lone surrogates answer NotImplemented and the Python packing runs
  and raises as before. The channel records are validated and packed once per tuple of frozen `Channel`s.
  `tests/test_display_codec.py` compares bytes, exception types and messages over random frames with invalid
  cells mixed in. `encode_snapshot` 0.82 -> 0.19 ms.
- `_profile_tools` (inside every status) listed and parsed `devices/*.toml` and resolved the profile's folder
  each time; the presets are now kept while the folder's .toml names, times and sizes are unchanged. Status
  1.61 -> 1.03 ms.

Live: controller 6.8 -> 5.0% of a core after the snapshot step.
