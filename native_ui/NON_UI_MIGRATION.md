# UIを維持する非UI処理の移行

UIは現在の画面と言語のまま維持する。既存のコーデック、設定、保存データ、再生操作を保ち、処理単位ごとにCとの境界を固定して置き換える。Pythonを使う非UI処理はまだ残っており、全移行完了とは扱わない。

| 接続済み | 仕様と確認方法 |
| --- | --- |
| 通常試聴のRAW/EDU解析（C） | [RECORDING_IO.md](RECORDING_IO.md) |
| 通常再生の連続符号バッファ→C復号、PCM配列受取 | [PACKED_PLAYBACK.md](PACKED_PLAYBACK.md) |
| 通常試聴のFEC・秘話解除・連続復号（C、既存C復号器を借用） | [LIBRARY_DECODE.md](LIBRARY_DECODE.md) |
| 録音の固定音量・CRC加工（C） | [LIBRARY_POSTPROCESS.md](LIBRARY_POSTPROCESS.md) |
| 録音・ライブの聞き取り調整、録音用AGC、ライブ用SpeechAgc（C） | [LISTENING_DSP.md](LISTENING_DSP.md) |
| 欠落連続入力・回復判定・品質ゲイン・ピッチ波形・レート変換（C） | [PACKET_DSP.md](PACKET_DSP.md) |
| 受信統計の窓・カウンター、ピッチ周期探索（C、既存BLASを借用） | [RECEPTION_PITCH.md](RECEPTION_PITCH.md) |
| ピッチ補間の履歴更新と復帰クロスフェード（C） | [PLC_HISTORY.md](PLC_HISTORY.md) |
| 簡易減衰補完と音声・データ混在判定（C） | [DECAY_POLICY.md](DECAY_POLICY.md) |
| 秘話待機・ミュート・事前補完を引いた欠落入力の判断（C） | [PACKET_GATE.md](PACKET_GATE.md) |
| 復号結果に応じたブロック処理・AGC保持の判断（C） | [BLOCK_POLICY.md](BLOCK_POLICY.md) |
| 音声RMS/ZCRと鍵不一致の判定（C） | [VOICE_STATISTICS.md](VOICE_STATISTICS.md) |
| 秘話解除後のhard品質付き単一フレーム復号（C、既存復号器を借用） | [LIVE_FRAME.md](LIVE_FRAME.md) |
| 秘話解除後のsoft品質検証・棄却・単一フレーム復号（C） | [SOFT_FRAME.md](SOFT_FRAME.md) |
| 通話識別/鍵変更/RICHの受信準備統合、ライブ混合・再生枠の判断（C） | [RECEIVE_LIVE_OUTPUT.md](RECEIVE_LIVE_OUTPUT.md) |
| 優先音量保持・逐次通話選択・通話別prefill判定（C） | [LIVE_OUTPUT_POLICIES.md](LIVE_OUTPUT_POLICIES.md) |
| ライブPCM待機列の所有・追加/取出し/切詰め/解放（C） | [PCM_QUEUE.md](PCM_QUEUE.md) |
| ライブデバイスopen/start/write/close（C、sounddeviceと同じPortAudio DLL） | [LIVE_WRITER.md](LIVE_WRITER.md) |
| prepared C PCM→C書込の直接転送・中断可能な再接続待機（C） | [NATIVE_OUTPUT_TRANSFER.md](NATIVE_OUTPUT_TRANSFER.md) |
| 出力イベントのカウンター・復旧/表示指示の状態遷移（C） | [OUTPUT_CONTROL.md](OUTPUT_CONTROL.md) |
| デバイス待機・open/retry/write/復旧を実行するCスレッド | [NATIVE_DEVICE_LOOP.md](NATIVE_DEVICE_LOOP.md) |
| PCM・秘話パケットの逐次spool IO/peek/commit/PCM消費後切詰め（C） | [REPLAY_SPOOL.md](REPLAY_SPOOL.md) |
| RAW/EDUファイルIO・PCM WAVヘッダー更新/終話確定（C） | [RECORDING_WRITER.md](RECORDING_WRITER.md) |
| 録音保存可否・所有ファイルの公開/削除・共有違反の再試行（C） | [RECORDING_LIFECYCLE.md](RECORDING_LIFECYCLE.md) |
| 録音の日付フォルダー・直接ファイル列挙とサイズ/更新時刻取得（C） | [RECORDING_SCAN.md](RECORDING_SCAN.md) |
| 録音のPortAudio出力コールバック（C） | `src/library_audio.c` と `core/audio/library_audio.py` |
| 声織C版の対応する受信相当再生（C、EDUスナップショットは既存C++部品） | [RECORDING_METADATA.md](RECORDING_METADATA.md) |

残る処理と移行順序：

1. `VoicePlayback` に残る生入力の復号器/FECの受け渡し、鍵/PN生成、RMS/ZCR履歴の所有・受け渡しをまとめる。SACCH識別・鍵変更・RICHの受信準備は一つのC境界へ統合済み。秘話解除後のhard/soft品質付き入力はCへ接続済み。RMS/ZCR計算と鍵不一致の判定はCへ接続済み。ブロック単位の波形処理選択とAGC保持の判断はCへ接続済み。秘話待機・ミュート・欠落入力数の判断、簡易減衰、音声/データ判定はCへ接続済み。主要DSP・窓統計・周期探索はCへ接続済みだが、この制御と状態交換にはPythonが残る。
2. `AudioOutputWorker` に残る逐次通話オブジェクトの状態、準備/推論の実行、PCM供給とSDK設定解決・状態通知の接続を移す。逐次spoolのIOと位置管理はCへ接続済み。デバイス実行ループはCスレッドへ接続済み。主要な混合・再生枠・選択・prefill判定・C所有FIFO・直接転送・復旧状態遷移もCへ接続済み。
3. 録音ワーカー、メタデータ/JSON、索引更新/保存・木走査とキャッシュ管理・設定と鍵キャッシュの保存処理を移す。日付フォルダーと直接ファイルの列挙はCへ接続済み。保存可否・pending公開/所有ファイル削除はCへ接続済み。RAW/EDUのIOとWAVヘッダー更新/終話確定はCへ接続済み。既存ファイルと検索・更新の意味を維持する。
4. IPC、受信制御、サービスの起動・監視などの制御部分を移す。選択によってPythonワーカーを使う他の研究用ボコーダは別途互換検証し、機能を削除してPython不要とする方法は取らない。

各段階で、PCM・内部状態・再生長・取消と再試聴、処理時間、メモリを区分して検証する。使用中のDLLを上書きせず、ハッシュ名で並べて配置する。受信の停止・再起動は実装や検証のために自動実行しない。


2026-12-03: Recording index read and temporary-file replacement now use C by default; JSON, migrations and update ownership remain Python. Native cache probes are opt-in because the measured default path is faster. See [RECORDING_INDEX_STORE.md](RECORDING_INDEX_STORE.md).

2026-12-03: EDU root inventory in scan_edu also uses the native directory snapshot. Partial-day merge and map ownership remain Python; see RECORDING_INDEX_STORE.md.

2026-12-03: RAW header update and burst append are now grouped in one C operation; worker/session ownership remains Python. See RECORDING_WRITER.md.

2026-12-03: Native recording task FIFO and waits implemented and verified, but opt-in only after a measured slowdown. Default RecordingWorker still uses queue.Queue. See [RECORDING_TASK_QUEUE.md](RECORDING_TASK_QUEUE.md). This is not an adopted default migration.

2026-12-03: Batched call boundary/confirmation/rejection/admission policy is now C by default. Actual files and 12000 transitions match the reference; recording benchmark improved 55.209 -> 47.003ms per 600 bursts. Worker execution/session ownership remains Python; native task queue stays opt-in. See [RECORDING_CONTROL.md](RECORDING_CONTROL.md).

2026-12-03: Key-wait repair deadline filtering, insertion order and 256-session cap now use a native registry by default. Python retains recording references and actual repair dispatch. Active-session idle expiry iteration remains Python. See [REPAIR_WAIT.md](REPAIR_WAIT.md).

2026-12-03: Active-session idle expiration now uses an ordered native registry and conservative bound by default. Exact >2s arithmetic and sequential close failure order preserved. Python still executes close/repair and owns recording references; single-channel clock maintenance has a small measured overhead. See [IDLE_SESSIONS.md](IDLE_SESSIONS.md).

2026-12-03: Closed-call repair routing and WAV/EDU backup/publication/restoration are now C by default. Staged re-decoding/validation and repair queue/thread remain Python. Actual sharing failure and retained-backup cases verified. See [REPAIR_PUBLISH.md](REPAIR_PUBLISH.md).

2026-12-03: Private repair-stage PCM WAV and UTF-8 CRLF EDU writes now use buffered C output by default, one combined call per PCM/metadata row. Default/Koeori C repair files match exactly. RAW/JSON reading, decode orchestration and repair queue/thread remain Python. See [REPAIR_OUTPUT.md](REPAIR_OUTPUT.md).

2026-12-03: Repair RAW byte reads use a native duplicated-handle adapter with bounded BufferedReader refills; no snapshot/trailing-frame truncation. Header/layout and row validation still run in Python. Extra/truncated data and growth abort publication. See [REPAIR_INPUT.md](REPAIR_INPUT.md), including measured read overhead.

2026-12-03: Remaining work is tracked as eight packages in [MIGRATION_REMAINING_PLAN.md](MIGRATION_REMAINING_PLAN.md); halfway notification is due at four completed packages. Package 1 gained native source-stamp/canonical-WAV validation and EDU byte input; JSON/job control remain Python. See [REPAIR_SOURCES.md](REPAIR_SOURCES.md).

2026-12-03: TCP receive framing/storage is now batched C via an independent optional DLL; child-job lifetime assignment is C with legacy fallback. IPC body/command handling and service spawn/monitor loops remain Python. Packages 7/8 are In progress, not complete. See [IPC_FRAMING_SERVICE.md](IPC_FRAMING_SERVICE.md).

2026-12-03: Native repair job header/counters/tail/sample validation share the staged-output boundary; Python JSON and decoder iteration remain. Fixed invalid hex Unicode escape acceptance in native ordinary quality parsing. See [REPAIR_JOB.md](REPAIR_JOB.md).

2026-12-03: Repair EDU JSON parsing now defaults to a standalone C tokenizer with a thin CPython stable-ABI object bridge. Unknown fields and default/Koeori output remain exact; throughput is maintained. JSON serialization and job/decoder iteration remain Python. See [REPAIR_JSON.md](REPAIR_JSON.md).

2026-12-03: Repair metadata JSON serialization now defaults to C through the stable-ABI bridge, preserving exact formatting/unknown fields and error compatibility. Whole repair throughput maintained. Python decoder dispatch, line iteration and worker lifecycle remain. See [REPAIR_JSON_WRITER.md](REPAIR_JSON_WRITER.md).

2026-12-03: Staged repair metadata/decode iteration now defaults to C orchestration with unchanged selected Python decoder/packet bridges and old-extension reference fallback. Exact output/error ordering verified; whole repair speed maintained. This does not remove the Python runtime. See [REPAIR_LOOP.md](REPAIR_LOOP.md).

2026-12-03: Repair packet quality/call-state assembly now defaults to C with reusable field keys; all existing metadata semantics retained. Python packet constructor and selected decoder remain bridge dependencies. See [REPAIR_PACKET.md](REPAIR_PACKET.md).

2026-12-03: Repair WAV validation supports noncanonical RIFF/PCM extensible layouts in C with reference-equivalent frame counts, retaining unsupported-format errors and existing source/timeline checks. See [REPAIR_WAVE_CHUNKS.md](REPAIR_WAVE_CHUNKS.md).

2026-12-03: Repair input size/mtime evidence is now owned and compared in a per-job C snapshot with deterministic cleanup on success/no-op/abort and reference-compatible stat errors. See [REPAIR_SNAPSHOT.md](REPAIR_SNAPSHOT.md).

2026-12-03: Private repair stage creation, cleanup and retained-backup ownership now execute in C by default with old-DLL/long-directory reference selection. Real rollback failure preserves original backup. See [REPAIR_STAGES.md](REPAIR_STAGES.md).

2026-12-03: Closed repair lifecycle orchestration (setup, IO entry/exit, no-op, source check and publication selection) now defaults to C; decoder/object bindings and reference adapters remain Python. Exception-chain/cleanup parity and throughput verified. See [REPAIR_EXECUTION.md](REPAIR_EXECUTION.md).

2026-12-03: Ordinary repair PCM16 buffer conversion now uses a public stable-ABI C buffer copy, with immutable queue data and legacy dtype/layout/subclass conversion fallback. Decoder interfaces remain Python. See [REPAIR_PCM.md](REPAIR_PCM.md).

2026-12-03: Canonical repair row output now directly invokes the existing native PCM+UTF-8 metadata job writer via a live-owner/DLL capsule, avoiding Python row methods/ctypes wrapping. Legacy and overridden adapters retain their behavior. See [REPAIR_SINK.md](REPAIR_SINK.md).

2026-12-03: Canonical repair frame-state adapters (index/wait evidence/PCM registration/no-op complete) now execute in C through a versioned live-owner capsule; closed snapshots and overridden/reference adapters retain their semantics. See [REPAIR_FRAME_STATE.md](REPAIR_FRAME_STATE.md).
