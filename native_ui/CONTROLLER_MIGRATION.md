# Controller migration checkpoint — 2026-11-05

Baseline: `5ce8a33`, tag `pre-native-ui-migration-20261105`.
Migration branch: `feat/native-controller-ui`.

Implemented:

- C++ native window connects to a private loopback controller without blocking its render thread.
- Start/stop, existing profile/band selection, gain/AGC and squelch use the existing supervisor and settings helpers.
- Initial state is stopped; there is no implicit RF start. An existing SDR holder prevents starting another stack.
- Status and v2 display snapshots are coalesced. The existing C++ validator also validates memory snapshots.
- Shutdown half-closes and drains the connection to avoid Windows dropping requests when unread status data remains.
- The controller watches its launcher process handle and drains its own stack on launcher exit.
- Mock mode uses memory preferences and does not expose actual profiles for editing.
- HackRF profile LNA/VGA/AMP stages are preserved when starting.

Verification:

- 170 tests passed using the bundled Python environment: controller lifecycle/protocol plus existing display/card parity tests.
- 19 controller tests passed using system Python.
- Native C++ model test passed.
- Native hidden-window mock test passed with 97 channels and four snapshots: start, gain 42 dB/manual, squelch -63 dB, stop.
- Native replay regression scenarios passed: resize/Japanese input, 100/150/200% DPI and WARP.
- Rendered connected-mode capture inspected; controls and card area are visible.

Local diagnostic evidence: `diagnostics/native-controller-bundled` and `diagnostics/native-controller-regression`.
These generated captures/logs are excluded from Git. Build identity is in `bin/build.json`.

Still pending: actual RF/audio operation through this new path, full settings/audio/recording UI,
original main-window layout parity, OS IME operation and receiver performance under filesystem load.
RALCWI hardware/audio quality evaluation remains on hold. This checkpoint does not claim a complete Qt replacement.

## Main console parity — 2026-11-06

Implemented:

- `src/console.cpp` draws the original `ConsolePanel` (chamfered outline, rear honeycomb, COMMAND tab,
  orange idle / green live), `StatusLamp`, EVA-lettered session state, start/stop, band, SQUELCH readout,
  live volume / voice output, settings toggle, the settings panel (profile row, gain tab),
  process chips, the channel-history count pill and the status bar, using the Qt colours and tooltips.
- These parts use the Qt application font (MS UI Gothic 9 pt = 12 px), not the card/graph fonts.
- Fix: the controller now passes `--audio-settings` / `--record-dir` and the channel raster to the audio
  service, as the Qt window does. Before this, the native path ignored audio_settings.json entirely
  (volume, channel roles, recording settings).
- Volume (0..200 %) and voice output are written to the shared audio_settings.json; keys owned by the
  audio settings window are re-read and kept. Mock/test controllers never write the user's file.
- Process chip state is shared with the Qt window via the Qt-free `core/ui/process_status.py`.
- Controls that are not ported yet stay in place disabled with a "未移植" tooltip, never as working stubs.
- Unlike Qt 5 (no high-DPI scaling: pt fonts scale, px layout does not), the native window scales
  uniformly; in a narrow window the right-hand tool buttons wrap below instead of clipping.
- `build_native_ui.py`: rebuilds no longer fail on Japanese MSVC, where rules.ninja holds the
  include prefix in the ANSI code page.

Verification: 222 tests (controller, native display/card parity, Qt main window, stall watchdog);
mock start/gain/squelch/stop self-test; replay regression (self-test, 100/150/200 %, WARP);
stopped and running captures inspected. Running mock frame: 0.86 ms CPU median, 0.08 ms GPU (RTX 4070).

## Channel roles and card section — 2026-11-06

Implemented:

- Channel roles in the history grid: click / Ctrl+click / Shift+click selection, Esc clears, right-click
  menu with the original wording, partial counts（n/m）, conflict rules, "ソロをすべて解除" and "選択を解除".
  Excluded columns are greyed and hatched, role strips sit under the group row, silenced channels get the veil.
- Roles are written to audio_settings.json by raster frequency. The controller maps snapshot slots to
  frequencies with `channel_frequencies()`, the same function the audio service uses.
  Role constants, conflicts and menu wording now live in Qt-free `core/audio/channel_roles.py`, shared by Qt.
- Card section as in Qt: 詳細カード toggle (closed by default), 一覧 / 六角カード, only receiving
  channels plus those ended within 10 s (dimmed, 受信終了 / あと n.ns), stable honeycomb slots, empty state,
  and the "履歴 n" count. View options use the original QSettings keys (`detail_cards_open`, `cards_view`).
- The RX badge font falls back to MS UI Gothic for kana/kanji, as Qt does.

Verification: 258 tests, including slot parity with the original `HoneycombSlots` over 400 random updates
and a C++ tracker test; the controller self-test now right-clicks a history column and picks
受信・録音から除外 with simulated ImGui input, then waits for the controller to report it.

## Live band switching and patrol — 2026-11-06

Implemented:

- The band may change while receiving, as in Qt: same-geometry bands are retuned live through
  `StackSupervisor.set_band` (351⇄467, 468⇄465); others stop and reopen the stack. The audio service
  receives the new raster through audio_settings.json. The profile still requires a stop.
- 巡回 uses the original `BandPatrol` rules and QSettings keys (`patrol/*`); bands needing a restart are
  skipped for the session. `load_patrol` moved to Qt-free `app/band_patrol.py` (Qt reads it from there too).
  The patrol settings dialog is not ported; turning patrol on with fewer than two bands is refused with a note.
- Fix: display snapshot version 3 widens the group label from 8 to 32 bytes. "468中継" / "465中継" are
  9 bytes in UTF-8, so the native path could not show the 468/465 MHz repeater bands at all.
  Versions 1 and 2 remain readable; the controller now sends version 3.

Verification: 268 tests (live switch, reopen, patrol rotation/skip/hold, v3 Python→C++ interop);
mock capture after switching 351 → 468 while receiving.

Still pending for the main window: notifications, the settings window roles table, the patrol settings
dialog, the remaining settings tabs and every tool window. Not evaluated on real RF/audio.

Launch: `run_native_receiver.bat`, or `run_native_receiver.bat --mock` for hardware-free inspection.
The original launchers and replay-only `run_native_ui.bat` remain available.

## Application font and check boxes — 2026-11-07

- MS UI Gothic (the Qt application font) is now rasterized by Windows GDI through a custom ImGui font
  loader (`src/gdi_font.cpp`), with the font's hinting, gasp table and grayscale anti-aliasing, as Qt 5's
  Windows font engine draws it. stb_truetype drew the unhinted outlines, which looked bold and blurred.
  String widths equal GDI's own layout (`native_gdi_font_test`: 187 px for the same 18 px string).
- Plain check boxes use `fusion_checkbox()`: Fusion's 14 px (DPI-scaled) Base-filled box, Window.darker(140)
  outline and Text.darker(120) check mark, 6 px label spacing. It replaces ImGui's larger orange-tick
  boxes in the settings panel and the history row. Console check boxes keep CONSOLE_STYLE (13 px orange).
- The history row, its caption and the selection line use the application font in connected mode.

Verification: 475 native Python tests, 3 ctest tests, replay regression (100/150/200 %, WARP),
mock controller self-test; captures compared with the Qt window at 150 %.

## Antenna, soft auto gain, demodulation and frequency correction — 2026-11-07

Implemented (settings panel, アンテナ・ゲイン and 周波数補正 tabs):

- アンテナ端子 (editable list, `KNOWN_ANTENNAS` per driver) and アンテナに給電（Bias Tee） with the original
  warning before switching it on. Both are per profile and editable only while stopped, as in Qt.
  `DEFAULT_ANTENNA_TEXT` / `KNOWN_ANTENNAS` moved to Qt-free `app/profile_store.py` (Qt imports them from there).
- ソフト自動調整：通話中は上げない / 上限 (QSettings `gain/call_hold`, `gain/max_db`), enabled only for soft auto gain,
  hidden for HackRF. They reach the backend at start (`--auto-gain-call-hold`, `--auto-gain-max`, call-only/ignore
  channels from the channel roles) and go live through `set_auto_gain_options` / `set_call_channels`.
- 弱い局向けの復調 / 両方式で復調 (`demod/weak`, `demod/dual`) from the next start. The C channel bank is always
  on in the native path; its check box is shown checked and disabled with that explanation.
- 周波数補正 tab: the profile's freq_err_offset (stopped only), the 推定ずれ line from the running session's
  `freq_error` with 推定値を反映, and 自動で補正する (profile `freq_auto`, live `set_freq_auto`). On stop the last
  automatic correction is saved to the profile, as Qt does.
- Fix: the +/- buttons of the gain field now send the change (only typed edits did before).
- `--settings-tab N` opens a settings tab once, for captures.

Still not ported here: 受信信号の記録, ゲインを比較 / ゲインの動き / アイパターン windows, RF接続 / 詳細 / データ受信 tabs,
profile management buttons. Not evaluated on real RF.

## 音声・録音設定 window and 記録確認 — 2026-11-07

Implemented:

- 音声設定… opens the native 音声・録音設定 window (floating ImGui window, `src/audio_window.cpp`) with the
  音声・録音, チャンネル and 通知 tabs, the data folder line, 保存先… (shell folder picker), フォルダを開く,
  閉じる and 既存のSDR#録音フォルダを開く…. 無線機の接続 (radio bench) stays in the Qt window.
- The option list, labels, tooltips, ranges, special texts and defaults moved to Qt-free
  `core/ui/audio_options.py` (copied verbatim from the Qt window). `app/audio_controls.py` now reads its check
  list and tips from there; `tests/test_audio_options.py` keeps every Qt widget equal to the shared definition.
  The controller sends it once per status as `audio_schema`, the values as `audio`.
- Controller actions: `audio_check`, `audio_field` (validated by the field ranges; the legacy `crc_min_percent`
  key is dropped as Qt does), `notify` (CSM / user-code lists normalized as the Qt fields), `role_frequencies`
  and `clear_all_roles` for the channel table (includes roles outside the current raster), `data_dir`
  (also the QSettings `record_dir` / `record_dir_mode`) and `key_tool`.
- チャンネル tab: click / Ctrl / Shift selection, a box toggled on a selected row applies to all selected rows,
  right-click role menu with partial counts, 優先CH通話中の他CH音量, summary and すべて解除.
- 記録確認… on the console starts the 記録確認ツール (Tk) with `STD_T98_DATA_DIR`, as Qt does; mock mode never starts it.
- The main window no longer comes to the front on click (`NoBringToFrontOnFocus`), so tool windows stay above it.
- `--audio-tab N` opens the window on a tab, for captures.

Not yet: the native window shows no notifications (CallNotifier / health watch are Qt), so テスト通知 is disabled
and the tab says the settings are used by the Qt receiver. Not evaluated on real RF/audio.

## Notifications — 2026-11-07

Implemented:

- The controller decides notices with the original Qt-free logic: call starts from `CallNotifier` (通知 role
  frequencies, CSM and user-code lists, re-notice cooldown), receiver health from `HealthWatcher` (RF stall and
  recovery, residual frequency error, no calls for N minutes), 受信が停止しました when a process exits, and
  テスト通知. The notify rules follow audio_settings.json, re-read every 2 s so the Qt dialog's edits apply too.
- Notices are queued in the status (`notices`, last 20, increasing ids). The window delivers each new one once:
  a Windows notification from a tray icon (toast, as Qt's QSystemTrayIcon), `MessageBeep(MB_ICONASTERISK)`
  and the status bar line for 15 s, each following 通知 → デスクトップ通知 / 通知音を鳴らす. Notices queued
  before the window connected are not replayed. Clicking a call notice restores the window and selects its channel.
- Mock mode raises call notices from the demo traffic, so the path can be checked without hardware.
  Hidden test windows record notices (`notices_shown` in the report) without a toast or sound.
- Fix: the status bar is pinned to the bottom; the area above scrolls. With the settings panel open the status
  bar had been pushed below the window.
- Fix: the settings panel also folds when the state goes straight from stopped to running (mock start), as Qt folds it
  on every start.

Not yet: 処理落ち notices belong to the 処理状況モニタ, which is not ported.

## 処理状況モニタ — 2026-11-07

Implemented:

- The status bar's right-hand 処理モニタ button (coloured by the worst level, as Qt) opens the native window:
  モニタリングを有効にする / 処理落ちを通知 (QSettings `perf_monitor/on`, `perf_monitor/notify`), the RF処理 / 音声 /
  CPU / 画面 rows, the 10-minute chart, どこで止まったか (stall breakdown and log) and 音声の欠落ログ.
- The controller runs the original Qt-free `PerfMonitor` once a second while the monitor is on (RF rate from the
  spectrum, audio dropout log, CPU per process including this window and the controller, stall reports) and sends
  it as `perf`. As in Qt the services measure stalls only when the monitor was on at start (`STD_T98_TIMING`), and
  処理落ちしています / 処理落ちが解消しました go through the notification path.
- Deliberate differences (usability): 画面 is the native window's own frame interval (Qt measured its GUI timer);
  the CPU detail names processes in Japanese (RF受信部, 画面, 管理, …) instead of role keys; the window opens sized
  to and inside the screen.
- `--perf-tab N` opens the window on a tab, for captures.

## 利用監視: collection and logging — 2026-11-07

- The usage monitor's always-on part moved out of the Qt window into Qt-free `app/usage_recorder.py`
  (`UsageRecorder`: call judging, congestion tracking, daily call log and radio stats, permit-list / alias file
  reloads, alert throttling). `UsageMonitorWindow` keeps its UI and delegates to it; `Column` moved to Qt-free
  `app/channel_column.py` (re-exported by `app.channel_waterfall`).
- The controller now runs it while receiving, as the Qt window does even when closed: DQPSK bursts count as
  activity, open channels get their level, calls still on the air at stop are logged, the congestion history is
  saved. Settings use the Qt keys (`usage_monitor_enabled`, `usage_notify_enabled`, `usage_alert_cooldown_min`).
  違反・未登録 alerts go through the notification path. Before this, receiving with the native window wrote no
  usage logs at all.
- Mock mode and controllers with memory preferences (tests) log into a temporary folder, never the user's std98_data.

## 利用監視 window: 適合監視 — 2026-11-07

- 利用監視… opens the native window: the verdict counts (ON AIR, 適合, 違反, 未登録, 未確定, CSM不明), 違反・未登録を通知,
  同じ通知の間隔, 監視を有効にする, and the 適合監視 tab with the live calls and the finished-call log (newest 500 for the
  chosen filter, with the total), 選択した交信の録音を再生 (double-click too; opens the 記録確認ツール on that
  recording, reusing a running one), ログフォルダを開く and 集計をリセット (asks first).
- Call rows are sent only while the window is open (`usage_view`), refreshed once a second while receiving.
- Deliberate differences (usability): clicking a verdict count filters the log in place (Qt opened a separate list);
  the log has a verdict filter instead of only 違反・未登録・未確定だけ.
- 混雑度, 許可設定, 受信品質, 通話の頭 and レポート出力 are not ported yet; their tabs say so. The data behind them is
  still recorded while receiving natively, so the Qt window shows it.
- `--usage-tab N` opens the window on a tab, for captures.
- Fix: the design manifest's source hash for `app/app/channel_waterfall.py` follows the `Column` move (the native
  build refused to run since the previous commit); the design assets themselves are unchanged.

## 利用監視: 混雑度 — 2026-11-07

- The 混雑度 tab: 使用中ch, 最混雑ch, its average, 全体平均 and 交信回数, RANGE (15 min … 24 h), SORT and
  交信のあったchだけ, and per channel the minute heat strip, the average / min–max / now gauge and the numbers, with
  the same colours and hover texts as Qt's CongestionBoard.
- The controller sends it only while that tab is visible, every 2 s, sorted and filtered, with each channel's minute
  shares averaged into at most 180 columns (a 24 h view would otherwise be 97 × 1440 values per update).
- Opening the window loads the saved congestion history for the current raster, as Qt does.

## 利用監視: 許可設定 — 2026-11-07

- The 許可設定 tab edits the permit list in place: SEARCH (CSM, alias, UC, ch, note), editable CSM / UC / 秘話番号 /
  ch / 秘話 / 備考 cells, the read-only alias, call count, last call and registration date, 行を追加, 選択行を削除
  (tick the rows), 保存して適用 and ファイルから再読込 (asks before discarding edits). The tab title marks unsaved edits.
- The controller validates and saves with the Qt code paths (`PermitRule.parse`, `registered_from`, `save_rules`),
  applies the list at once and reports errors by row without saving. The window keeps its edits until the answer to
  its save arrives (a `saves` counter), so a refused save never loses them.
- A file saved by another tool (記録確認ツール, the Qt window) is picked up within seconds; with unsaved edits in the
  table the edits stay and the tab says the monitor already follows the file, as in Qt.
- Not yet: the 交信一覧 dialogs' add/edit/bulk rule actions. Unsaved table edits survive closing the 利用監視 window but
  not quitting the application (Qt asks first).

## 利用監視: 受信品質 and 通話の頭 — 2026-11-07

- 受信品質: RANGE, グラフの指標, 集計単位 (局 / ch), FILTER, 交信数 N 以上, 測定のある局だけ, 時間軸を揃える,
  受信レベルを揃える, the sortable station table (click a row to chart it) and the per-call chart with Qt's legend and
  marks (level dots on the dB scale, the metric as squares on the % scale, the 5-call level trend, ticks for unmeasured
  calls, hollow marks for CSM不明, ▲ above a shared scale).
- 通話の頭: RANGE, the summary and the sortable per-frequency table of how each recording's opening sync burst was
  received.
- The filtering, default selection and chart axis rules moved to Qt-free `app/usage_views.py`; the Qt window now
  calls them too (no duplicated logic). The controller computes both tabs only while visible, every 5 s.
- On the real data folder (read only): 通話の頭 over 7 days (8539 recordings) 0.04 s; 受信品質 670 stations 0.36 s the
  first time, 0.05 s after.
- 利用監視 now has every tab of the Qt window; レポート出力 and the call-list dialogs' rule actions remain.

## 利用監視: レポート出力 — 2026-11-07

- 適合監視 → レポート出力… opens the report dialog: 期間 (今日, 昨日, 直近7日, 今月, 先月, 期間を指定 with two
  YYYY-MM-DD dates; typing a date switches to 期間を指定), 形式 (HTML / CSV), the live summary line, 書き出す… (the
  shell save dialog in the log folder with the Qt default name) and 閉じる. HTML opens in the browser after writing.
- The period presets and the summary moved to Qt-free `app/usage_report.py` (`preset_dates`, `day_range`,
  `report_summary`); the Qt dialog converts its QDates and calls them. The controller writes with the same
  `write_html` / `write_csv`.

## データ整理 — 2026-11-07

- データ整理… opens the native window: the data folder and totals, 再集計, the days × kinds table (click / Ctrl /
  Shift selects days), 消す種類 (WAV is disabled when 録音 is ticked), the selection size, 選んだ日のデータをごみ箱へ…
  with the confirmation listing each kind's days and size, and the 自動削除 box (on/off, 残す日数 per kind, 容量の上限
  and its kinds, the preview, この設定で今すぐ削除…, the last run).
- The automatic clean-up now also runs in the controller (1 min after start, then hourly, also while stopped), as
  Qt's AutoCleaner did in the Qt window; before this the native application never ran it. Settings use the Qt keys
  (`cleanup/*`); the last run is recorded in `cleanup/last_run`.
- Cleaning runs on a worker thread with one lock, moving files to the recycle bin with the Qt code path
  (`core.audio.data_cleanup.clean`). A demo or a controller with memory preferences never deletes anything.
- Shared Qt-free helpers in `app/data_cleanup_service.py` (policy from settings, preview, confirmation lines,
  totals, result text); the Qt window uses them too. Test data folders moved to `tests/tests_support_cleanup.py`.

## ゲインの動き — 2026-11-07

- 設定 → アンテナ・ゲイン → ゲインの動き… opens the native window: 方式 / ゲイン / 自動調整の判断 lines, the input level
  against the auto-gain zones (overload, comfortable, quiet, the restore guide, clip ticks) and the gain steps with
  the decision marks (▼8, ▼4, ▲2, ↺, AMP, 上限), as Qt's GainChart.
- The controller keeps the last 10 minutes of the backend's gain_state (cleared at each start) and sends it only
  while the window is open, once per new report.
- History, validation and all the wording moved to Qt-free `app/gain_history.py`; the Qt window uses it.

## Profile tools and the 詳細 tab — 2026-11-07

- Profile row: 機器から作成… (device template + name; an existing name needs 上書きする), ファイルを開く… (shell file
  dialog, .toml), SDR を検出 (the controller detects on a worker thread; SoapySDRUtil --find can take tens of seconds,
  and the result lists driver / label / serial with whether the profile's driver is connected) and 管理 (名前を変更…,
  複製…, 削除… to the profile folder's .deleted), all with the Qt profile_store code paths, stopped only.
- 使用する機器 row: the profile's device, 機器を割り当て… (detect, then pick a unit with a serial of the profile's
  driver; warns that the frequency correction belonged to the previous unit) and 割り当て解除.
- 詳細 tab: the effective settings from `preview_config` (monospace, re-read only when the profile, its file, the band
  or the correction changes) with its warnings, and 追加引数 (QSettings `backend_args`, refused if it cannot be parsed),
  appended last to the backend arguments at start as Qt does.
- A demo never runs SDR detection.

## データ受信 tab — 2026-11-07

- The tab's settings (QSettings `dqpsk/*`): on/off (stopped only), 対象周波数, 全chを監視する, 保存先, RTCM3・解析結果を保存する
  and チャネルIQも保存する, with Qt's enabling rules and tooltips.
- The native start now adds the data-reception arguments and, as MainWindow.start_stack, refuses fixed frequencies
  outside the SDR band before opening anything. Before this the native path never received π/4-DQPSK data.
- Settings reading, argument building and the band check moved to Qt-free `app/dqpsk_settings.py`; DqpskControls uses it.
- Not yet: the 受信データ・保存済みデータを解析… dialog (the tab says so).

## RF接続 tab: local, IP client and RF server — 2026-11-07

- The tab: 動作モード, Correct IQ (also live), 待受IP / サーバIP, TCPポート, 最大接続数 (server), アクセスキー with
  キー生成 (BCryptGenRandom, as secrets.token_hex(16)) and 表示, 配信形式 (server) and the mode's hint; the network line
  while a client or server runs. The start button reads 配信開始 / 接続・受信開始 / 受信開始 as in Qt.
- The controller's start now follows the mode (MainWindow.start_stack / RemoteRFWindow): a server opens the SDR with
  the `--rf-*` arguments and demodulates only for frame delivery (no data reception); an IP client first fetches the
  server's metadata on a worker, writes a temporary client profile, takes the server's channel raster for its
  channels, snapshots and audio roles, and starts without opening an SDR (no SDR-holder check). A failed connection
  stops with the error; stopping returns to the profile's raster. Correct IQ off adds `--no-correct-iq` in all modes.
- Settings, validation, hints and the argument building moved to Qt-free `app/rf_settings.py`; the Qt controls use its
  hint text. The settings panel has no 未移植 tab left.
- Not evaluated against a real RF server/client pair.

## 2026-11-07: 帯域の巡回 (the 巡回 "…" button)

- `save_patrol`, `check_patrol`, the note text and the field ranges moved to Qt-free `app/band_patrol.py`; the Qt
  `PatrolDialog` and the controller save through the same function (QSettings `setValue` / Preferences `set`).
- The status carries `patrol_settings` (bands, times, every band's name, the ranges, the note); the
  `patrol_settings` action saves only two or more bands and values in range. Turning patrol on with fewer bands no
  longer points to the Qt version.
- Native `src/patrol_window.cpp`, opened by the "…" next to 巡回: edits a copy, OK saves, キャンセル discards (as the
  Qt dialog); fewer than two bands shows the reason above OK. Capture with `--patrol`.

## 2026-11-07: アイパターン

- A third controller packet kind carries the eyes (binary, not JSON: up to 97 channels × 4 Hz of 96×64 images).
  Kind 3 = u8 version 1, u16 count + u16 OPEN channel indices, u16 count + eyes (u16 index, width, height;
  f32 opening %, spread %, centre Hz, range; u8 active; width×height bytes). The controller publishes one only
  while the window is shown and something changed (new eyes or the OPEN set); the client queues every packet
  (at most 64) so none is lost to the render thread's coalescing.
- Controller action `eye`: `open` (shown and not minimized), `selection` (saved per raster as
  `eye/channels/<first Hz>_<count>`), `only_calls`, `include_idle`, `persistence`, `tile_size`, `keep_seconds`
  (QSettings `eye/...` as the Qt window). The backend gets `set_eye_channels` (retried until its control link is up,
  and again after every start); closed or minimized sends an empty set, so the backend draws nothing.
  Status `eye`: source ok / stopped / client (frame delivery) / server, labels, selection and the preferences.
  Mock mode synthesizes 4FSK eyes of the receiving channels through the real `eye_image_python` / payload path.
- Native `src/eye_window.cpp` ports EyeTile (persistence, card OPEN hold 2 s, whole-call record from the summed
  eyes, 12-call history, 100 ms fade), the fixed grid positions with gaps (packed only on 終了分を消す / selection
  changes), the focus view with the history strip (double click, Esc), the channel picker and the controls.
  Eyes are D3D11 dynamic textures through the phosphor table. Capture with `--eye`.
- Differences: no radial vignette; ⏸ is drawn as ‖ (MS UI Gothic has no ⏸). Not evaluated on a live receiver.

## 2026-11-07: ゲイン比較

- The window's texts, setting parsing, the total line, start checks, progress, table rows, the best row, the
  summary and the spectrum floor moved to Qt-free `app/gain_compare.py`; `GainCompareDialog` and
  `MainWindow._spectrum_floor_db` use them.
- The controller runs the comparison on its owner loop (1 s tick), so it goes on with the window closed:
  `gain_compare_form` (candidates, dwell_min, rounds; refused while comparing), `gain_compare_start`,
  `gain_compare_stop`, `gain_compare_use` (row → the `gain` action, which also saves to the profile — the native
  settings have no separate 設定に保存), `gain_compare_folder`. Each setting is applied through the gain retry
  (`set_gain(auto, dB, panel's AGC choice)`); the user's gain comes back at the end, on stop, or when reception stops.
  The analysis runs on a worker and writes the CSV to the data folder's `gain_compare/` (a temp folder for mock /
  memory preferences). Status `gain_compare`: form, total, can_run, status line, rows, best, summary, texts.
- Native `src/compare_window.cpp` (ゲインを比較… in the アンテナ・ゲイン tab): form, start/stop, the table with
  two-line headers and the best row in green, 選んだ設定を使う / 結果のフォルダを開く. Capture with `--gain-compare`.
- Not evaluated on a live receiver.

## 2026-11-07: データ受信の解析画面

- The analysis window's columns, texts, row values, JSON details and the saved-session reading (metadata.json plus
  the last 500 packet records from the tail of analysis.jsonl) moved to Qt-free `app/dqpsk_analysis.py`;
  `DqpskAnalysis` uses it.
- Controller: `dqpsk_view` (open/close), `dqpsk_load` (path), `dqpsk_live`, `dqpsk_message` (index, -1 = the whole
  session). Status `dqpsk_view` while open: mode line, rows (values + details), message labels and the selected
  message's details. Live states come from `aggregator.dqpsk`, republished at most once a second while the window is
  open and showing live data.
- Native `src/dqpsk_window.cpp`, opened by 受信データ・保存済みデータを解析… in the データ受信 tab. The details use
  Consolas so the JSON indentation lines up (Qt used the proportional application font). Capture with `--dqpsk-analysis`.
- Not evaluated with live π/4-DQPSK reception.

## 2026-11-07: 交信一覧からの許可（追加・編集・削除・まとめて追加）

- The editor's starting values, この交信の値を加える, the per-CSM bulk proposals (扱い choices, 既存 text, merged
  cells), the bulk rows → operations, rule summaries and the file changes (one rule / one bulk save, on the file as
  saved) moved to Qt-free `app/usage_rule_edit.py`. `UsageMonitorWindow.change_rule` / `apply_bulk`,
  `RuleEditDialog`, `BulkRuleDialog` and `CallListDialog` use it; the old names stay importable from the window module.
- Controller: `usage_select` (selected call row ids), `usage_rule_add` / `usage_rule_edit` / `usage_rule_delete`
  (index into the PERMIT rows), `usage_rule_merge`, `usage_bulk_open` / `usage_bulk_apply` / `usage_bulk_close`.
  With the 適合監視 tab shown, status `usage` carries `permit` (caption, the first selected call's CSM rules with the
  match against that call, editor fields, starting cells), `bulk` (while open), `permit_status` (answer count, text,
  error, which dialog keeps an error) and `rule_merge`. After a change the monitor re-reads the file and the 許可設定
  tab gets a new version (its unsaved edits are kept as before).
- Native: no separate call-list window — the 適合監視 tab's two lists take Ctrl/Shift multi-select and the PERMIT
  panel sits under the log (usability over parity: the chips already filter the log). The editor, delete
  confirmation and まとめて許可に追加 are modal popups. Capture the bulk dialog with `--usage-bulk` after
  `usage_bulk_open`.

## 2026-11-07: 受信信号の記録（解析用）

- Texts, the length range, the size estimate, the file name and the backend state lines moved to Qt-free
  `app/iq_capture.py`; MainWindow's capture row uses it.
- Controller: `iq_capture_seconds` (QSettings `capture_seconds`, 10–600) and `iq_capture` (local reception only:
  `supervisor.capture_iq(<data>/iq_capture/<time>.cf32, seconds)`); status `iq_capture` (seconds, can, active, text)
  follows `aggregator.iq_capture` and reports the saved file in the status line.
- Native: the row at the bottom of the アンテナ・ゲイン tab replaces the 未移植 note. Not evaluated on a live SDR.

## 2026-11-07: 帯域の管理（帯域の追加・編集…）

- Qt-free `app/band_editor.py`: the dialog's texts, list lines, width / preview lines, count from the end frequency,
  the save checks (`check_specs`), 複製 of a built-in band, and `BandEditor` — the whole edit state (selection,
  field updates, 新規 / 複製 / 削除 with the in-use refusal, 保存 / 破棄) for the controller. `BandManagerDialog`
  uses the texts and checks.
- Controller: `band_manager` (open/close) and `band_edit` (op select / update field value / add / duplicate / delete /
  save / discard); status `band_manager` while open. Saving follows MainWindow._on_bands_edited: a deleted band
  leaves the selection, the cards are rebuilt while stopped, an edited band in use says to choose it again. A mock
  or memory-preference controller saves to its data folder, never the user's std98_data.
- Native `src/band_window.cpp` from the band combo's 帯域の追加・編集… (the last 未移植 entry of the panel): list,
  form (numbers sent on Enter / +/- / leaving the field), 保存 / 閉じる with the save question. Capture with
  `--bands`. The 受信信号の記録 length field now sends the same way.

## 2026-11-07: 音声設定「無線機の接続」タブ

- Texts, the input / output / channel choices (with 見つかりません entries), the stored keys and the level line moved
  to Qt-free `core/ui/radio_bench_options.py`; AudioControls' tab uses it. The meter and the test vowel stay in
  `core/audio/radio_bench.py`.
- Controller: `radio_bench_view` (the tab shown: lists the devices on a worker — PortAudio takes about 0.5 s; hidden:
  the meter and the test sound stop), `radio_bench_refresh`, `radio_setting` (input / channel / frequency / output /
  level → audio_settings.json), `radio_meter` (on), `radio_test` (seconds / stop; the default-speaker refusal comes from
  `ProbeSound`). A 0.2 s tick updates the meter and playback lines. `sound_devices` can be injected (tests); a mock
  controller never opens audio devices by itself.
- Native: the tab replaces the 未移植 note; the first test sound asks once per session, as the Qt dialog.
  Not evaluated with the radio connected. With this the native UI has no 未移植 entries left.

## 2026-11-08: first live run and 利用監視 frame time

- First run on the real RTL-SDR through the controller (351/467 MHz, about 14 minutes): start 4.6 s, first display
  data 14 s, RF 99–100 % of real time, live band switch 351↔467 in about 1 s, 72 calls recorded, 記録確認 launch,
  受信信号の記録, stop in 0.4 s with every child process gone. Listening, a visible window with IME, RF server/client
  and the radio connection were not part of it.
- That run showed the 適合監視 tab and アイパターン over 31 ms per frame. Fixes: the call lists and the 受信品質 table
  draw only their visible rows (ImGuiListClipper), the 受信品質 sort compares strings without `dump()`, and the window
  copies the controller status only when it changed (`ControllerClient::status_if_changed`) instead of every frame —
  with 利用監視 open the status carries hundreds of rows.
- Median CPU per frame against the real controller, stopped: 適合監視 13.0 → 4.4 ms, 受信品質 7.4 → 1.7 ms, main
  1.5 → 1.1 ms. Receiving: 適合監視 5.7 ms, アイパターン 1.6 ms, main 1.2 ms.
