# C++移行計画（受信アプリからPythonをなくす）

作成: 2026-12-05。次回以降の作業の起点。詳しい経緯と各段階の検証は `native_ui/CONTROLLER_CPP_DESIGN.md`（1〜13節）、表は `native_ui/CONTROLLER_C_PLAN.md`。

目標: 受信アプリのプロセスを、すべてC/C++にする（CPUの削減は副産物。Pythonから呼ぶCは途中段階で、完了とは数えない）。

## 1. 今の姿（2026-12-05）

| プロセス | 実装 | 状態 |
|---|---|---|
| 窓 `multireceiver_native.exe` | C++（ImGui） | 済み |
| RFバックエンド `rf_backend.exe` | C | 既定で使用。起動計画（`--write-plan`）はまだPython |
| プロトコル `protocol_service_*.exe` | C | 既定で使用 |
| コントローラー | Python（既定） / C++ `controller_native.exe`（選択） | C++版は受信の核を持ち、残りの機能はPythonの追随役が担当 |
| 音声サービス `std_t98_multi_audio_service.py` | Python（1,846行＋`core/audio` 71ファイル。C部品あり） | 未着手 |
| 秘話サービス `std_t98_multi_secret_service.py` | Python（onnxruntime） | 未着手 |
| 記録確認ツール `key_tool.py` | Python（Tk、9,169行） | 未着手 |
| 起動 `run_native_receiver.py` ＋ `.bat` | Python | 未着手 |

C++コントローラー（`native_ui/controller/`）が持つもの: 受信スタックの起動と監督（`supervisor`）、起動引数（`start_args`）、設定ファイル（`preferences`）、プロファイルの読み書き（`toml`、`profile_edit`）、
帯域と受信方式（`bands`、`reception_plan`）、音声設定ファイル（`audio_settings`）、状態JSONの25キー（`status_core`）、表示フレーム（`frame`、`aggregator`）、窓との接続（`controller_server`）、
SDRを使う別プロセスの検出（`sdr_holders`）、追随役のPythonとのつなぎ（`follower_link`）。要求: `start stop status profile band gain squelch role clear_role role_frequencies clear_all_roles view volume voice_output prevent_sleep shutdown`。

追随役（`app/tools/native_controller.py --follower`、`core/ui/follower_stack.py`）: C++から、受信の開始・停止、サービスの状態パケット、処理の札を受けて、Pythonの機能をそのまま動かす。
受け持ち: 状態の18キー＋`playing_levels`（`patrol patrol_settings tuner audio notices perf usage cleanup gain_monitor profile_tools dqpsk rf eye gain_compare dqpsk_view iq_capture band_manager radio_bench`）と、C++が持たない要求（約75種）。
追随役からの制御（巡回の帯域、IQ記録、アイのチャンネル、自動調整の詳細、周波数の自動補正、IQ補正）は、C++が実行する。

起動: `DCR_Receiver_cpp_controller.bat`（または `run_native_receiver.py --controller native`、環境変数 `STD_T98_CONTROLLER=native`）。通常の `DCR_Receiver.bat` はPythonのコントローラー。

実測（2026-12-05、467 MHz受信中、Pythonコントローラーでの起動）: RFバックエンド 12.7%、窓 9.7%、Pythonコントローラー 4.2%、音声サービス 1.4%、記録確認ツール 0.5%。

## 2. 進め方（毎回同じ）

1. Pythonの該当部分を読み、入出力（ファイル、状態のキー、要求、制御）を決める。
2. C++に移す。Pythonは参照として残す。
3. 差分試験: 同じ入力でPythonと比べる（乱数の入力列、実際の記録、ファイルのバイト）。`app/tests/test_controller_*.py` の形（試験用の小さな実行ファイル `controller_*` をstdinのJSONで動かす）。
4. 追随役から外す: C++がそのキーと要求を持ち、`kFollowerKeys`（`controller_app.cpp`）と要求の中継から外す。
5. 実機: 窓をつないで受信しながら確認（`/tmp/drive.py` 相当の、要求を送って状態を見るスクリプト）。受信は必ず再開して終える。
6. 作業はworktree `D:\ai\DCR_Receiver-ui-logic`（ブランチ `feature/ui-logic-native`）で、`git merge --ff-only` で main へ。改行コードはファイルごとに保つ（PythonでCRLFを数えて確かめる）。

ビルド: `vcvars64.bat` のあと `cmake --build native_ui\build --config Release --target <target>`。`controller_native.exe` は `native_ui/bin` に出る（追跡しているバイナリ。更新したらコミット）。
試験: `py -3.12 -B -m pytest tests/test_controller_*.py`（`STD_T98_CUSTOM_BANDS=` を空に）。

## 3. 段階4: 追随役の機能をC++へ（順番と理由）

先に「受信中ずっと動く・CPUを使う」ものを移し、追随役の負荷を減らす。次に、既にCの部品があるもの。最後に、Pythonの外部ライブラリに縛られるもの。

| 順 | 内容 | Python側 | 既にあるCの部品 | 見立て |
|---|---|---|---|---|
| 4c | **済み（2026-12-11）** 再生レベル（`playing_levels`）をC++（`playing_levels.cpp`）で作り、追随役は表示フレームの作成・配信とスペクトルの復号をやめた（受信フラグだけ作る） | `_playing_tick`、`ChannelLevels` | フレーム（済み） | 差分試験 `tests/test_controller_playing.py`（Pythonの `_playing_tick` と一致） |
| 4d | **済み（2026-12-11）** 使用状況（利用監視）。**4d-1 済み（2026-12-11）**: 交信の追跡と記録の核（`controller/usage_monitor.cpp`: `UsageMonitor` `RadioStats` 日ごとのログ書き込み `UsageRecorder` の通知の間引き）。Cの `permit_rules.c` `call_log.c` `key_store.c` を `controller_core` にリンクして使う。`tests/test_controller_usage.py` が乱数の受信列でPythonと比べる（日ごとのログはバイト一致）。**4d-2a 済み**: 混雑度（`occupancy_tracker.cpp` と `.npz` の保存・読み込み `npz_io.cpp`。Pythonの圧縮ファイルを読み、numpyが読める形で書く。`tests/test_controller_occupancy.py`）と `UsageRecorder` への組み込み。**4d-2b 済み**: DQPSKの重ね合わせと再生中チャンネルのレベル付与（`usage_feed.cpp`、`Controller._feed_usage` と同じ。試験は `test_controller_usage.py` の `feed_raw`）。**4d-3a 済み**: 許可設定の編集（追加・編集・削除・まとめて許可に追加。`usage_rules.cpp`、`usage_rule_edit.py` と同じ。`tests/test_controller_usage_rules.py`）。**4d-3b 済み**: 状態 `usage` の交信・混雑・許可設定タブと、許可・表示の要求（`usage_session.cpp`。実際のPythonコントローラーの `_usage_status` と、`tests/test_controller_usage_status.py` で突き合わせ）。**4d-3c 済み**: 受信品質（`quality_view.c`）・通話の頭（`sync_*.jsonl`）・レポート（`usage_report.c`）の各タブ、`usage` の有効化・通知・間隔、`usage_play` の録音探し（`usage_tabs.cpp`。同じ試験）。**4d-4 済み（2026-12-11）**: `controller_app` につないだ。集約器から `feed`、状態キー `usage` はC++が作る（追随役の `usage` は使わない）、`usage*` の要求は追随役へ中継しない、停止時に交信を締めて混雑度を保存、環境設定の読み込み・書き込み。追随役側は、利用監視を回さない（`_feed_usage` を飛ばす）、通知は `usage_notice`、録音の再生は `open_recording` で受ける。**実機での確認と、追随役のCPUの測定は未実施** | `usage_monitor.py` 956、`usage_recorder.py` 194 | `permit_rules.c` `call_log.c` `occupancy.c` `usage_report.c` `quality_view.c` | 大。山は4d-2 |
| 4e | **一部済み（2026-12-11）** 通知・健全性。呼び出し開始の通知（`CallWatch`）と受信の異常監視（`HealthWatch`）をC++（`watchers.cpp`）に移した。通知の待ち行列（番号と通知音）はまだ追随役が持ち、C++は `notice` 要求で渡す（4g・4iで音声設定と一緒に移す）。`tests/test_controller_watchers.py`。**条件付きIQ記録（`iq_trigger`）は4hへ**（IQ記録の画面・状態と絡むため） | `call_notifier.py` 99、`health_watch.py` 88、`iq_trigger.py` 128 | `watch_logic.c` | 中 |
| 4f | **済み（2026-12-11）** 巡回。`patrol.cpp`（設定・次の帯域・判定はCの `wl_patrol_due`）と、`patrol` / `patrol_settings` の要求、状態キー、巡回の実行（`patrol_tick`）をC++に移した。追随役は巡回しない。`tests/test_controller_app.py` が時刻をずらした巡回の動きまで突き合わせ | `band_patrol.py` 107 | `watch_logic.c`（BandPatrol） | 小 |
| 4g | **済み（2026-12-11）** 処理状況モニタ。測定の核（`perf_monitor.cpp`）と、状態キー `perf`・`perf` の要求・毎秒の測定と通知・環境変数 `STD_T98_TIMING`・`window` の要求の受け取り（`perf_session.cpp`、`controller_app`）をC++に移した。追随役は測らない。`tests/test_controller_perf.py`（Pythonコントローラーと突き合わせ） | `perf_monitor.py` 661 | なし | 中 |
| 4h | **済み（2026-12-11）** **4h-1 済み（2026-12-11）: ゲインの動き**（`gain_history.cpp`、`gain_view` の要求、状態キー `gain_monitor`。`tests/test_controller_gain_history.py`）。**4h-2 済み: IQ記録（手動）と条件付きIQ記録**（`iq_capture.cpp`、要求 `iq_capture` `iq_capture_seconds` `iq_trigger`、状態キー `iq_capture`。`tests/test_controller_iq_capture.py`）。**4h-3 済み: アイパターン**（`eye_pattern.cpp`。画像の復号はCの `npz_inflate`、要求 `eye`、状態キー `eye`、kind 3 のパケット。`tests/test_controller_eye.py`）。**4h-4 済み: ゲイン比較**（`gain_compare.cpp` 設定・進行・集計・CSV、`compare_session.cpp` 画面の状態と要求と毎秒の進行、集計は別スレッド。解析の依存はPythonの標準機能だけで、移せた）。`tests/test_controller_gain_compare.py`（CSVはバイト一致）と `test_controller_app.py` | アイパターン、IQ記録（手動）、ゲインの動き、ゲイン比較 | 各 60〜384 | なし | 中。ゲイン比較の解析はPythonの解析モジュールに依存 → 解析だけ別プロセスのツールとして残す案 |
| 4i | **4i-1 済み（2026-12-11）: チューナー**（`tuner.cpp`: アンテナ・バイアスT・自動調整・復調・周波数補正・推定の適用・自動補正、状態キー `tuner`。機器ごとの補正値 `device_calibration.cpp` を起動時の設定にも反映するよう直した）。**ラジオベンチ（段階5の準備）済み: `radio_bench` と `radio_*` 5要求。PortAudio（sounddevice）は、タブを開いている間だけ動く補助プロセス `app/tools/radio_bench_service.py`（1行1JSON）が担当し、C++ は要求を渡して状態を受け取る（`radio_service.cpp` `radio_tools.cpp`）。これで、Pythonコントローラーの要求88種のすべてがC++で扱える。追随役の仕事はなくなった。**記録確認ツールの起動（段階5の準備）済み: `key_tool` `open_recording` と、起動時の常駐ツール（`key_tool.cpp` `key_tool_tools.cpp`。インスタンス接続はWinsock、起動はpythonw）。追随役に残るのはラジオベンチだけ。**ボコーダー一覧（段階5の準備）済み: `audio_engine` / `refresh_audio_engines` と `audio.vocoders*` をC++に移し、利用可否は短命の補助プロセス `app/tools/vocoder_catalog.py` が読む。**4i-8 済み: 帯域の管理（`band_manager` と `bands_saved`、`band_tools.cpp`、`load_custom_specs`）。**4i-7 済み: データ解析（`dqpsk_view` と `dqpsk_load/live/message`。`dqpsk_view.cpp` `dqpsk_tools.cpp`）。**4i-6 済み: プロファイルの道具の表示（状態キー `profile_tools` 全体: 詳細タブの要約 `config_preview.cpp`、受信方式の一覧、機器の例、`backend_args`、SDR検出 `sdr_detect.cpp`）。**4i-5 済み: データ整理（状態キー `cleanup`、`cleanup_view/refresh/settings/delete/run_now`、自動削除。走査は `data_inventory.c`、ごみ箱は SHFileOperationW）。**4j-2 済み: 通知の待ち行列（状態キー `notices`）と `test_notification`。通知はC++だけで番号付けし、追随役へは送らない。**4j-1 済み: 音声設定の状態キー `audio` と要求（`audio_check/field/choice/speaker/playback_mode/listen_reset`、`notify` の設定、`data_dir`）。ボコーダー一覧3項目と `audio_engine`/`refresh_audio_engines` は追随役のまま。**4i-4 済み: 受信方式の書き込み（`reception_plan`）と追加引数（`backend_args`）。**4i-3 済み: RF接続・データ受信**（`connection_settings.cpp`: 状態キー `rf`/`dqpsk` と `rf_settings`/`dqpsk_settings` 要求）。**4i-2 済み: プロファイルのファイル操作**（`profile_files.cpp` / `profile_tools.cpp`: 作成・開く・名前変更・複製・削除・機器の割り当て。状態キー `profile_tools` は追随役のまま）。残り: RF接続、データ受信（DQPSK）、帯域の管理、データ整理、プロファイルの道具、`reception_plan`、`sdr_detect`、`backend_args`、`data_dir`、`key_tool` ／ 設定画面: RF接続・データ受信（DQPSK）・帯域の管理・掃除・チューナー・プロファイルの道具 | `rf_settings` `dqpsk_settings` `data_cleanup` `config_preview` `profile_store` | `settings_logic.c` `data_inventory.c` `settings_toml.c` | 中。書き込みはバイト一致の試験 |
| 4j | 音声設定画面 | `audio_options.py` 400 | なし | 中。音声エンジンの一覧（`vocoders.catalog`）はPythonの解析モジュールで利用可否を調べる → 一覧をJSONに書き出す小さなツールを残すか、音声サービスのC化（段階6）で一緒に移す |
| 4k | 無線機の接続（ラジオベンチ） | `radio_bench_options.py` ほか | なし | sounddevice（PortAudio）に依存 → WASAPIをC++で直接 |

その他の残り: RFクライアント／サーバのモード、モック（デモ）モード、起動後の掃除（`housekeeping.tidy`）、追随役の制御の成否を返す仕組み（今は成功とみなす）。

## 4. 段階5: 追随役をなくす

### 4.1 追随役が今も担当していること（2026-12-11 時点）

Pythonの `core/ui/controller.py` の要求88種のうち、C++が扱わないのは次の13種だけ。状態キーは `profile_tools` / `band_manager` / `radio_bench` / `dqpsk_view` と、`audio` の中の `vocoders*` 3項目。

| 機能 | 要求・状態キー | 追随役が必要とするPython部品 | 方針（案） |
|---|---|---|---|
| ~~ボコーダー一覧~~ **済み** | `audio_engine` ほか | 補助プロセス `vocoder_catalog.py`（起動時と再確認のときだけ動く） | — |
| ~~プロファイル道具の表示~~ **済み（4i-6）** | `profile_tools`、`sdr_detect` | （C++へ移した） | — |
| ~~帯域の管理~~ **済み（4i-8）** | `band_manager` ほか | （C++へ移した） | — |
| ~~データ解析~~ **済み（4i-7）** | `dqpsk_view` ほか | （C++へ移した） | — |
| ラジオベンチ | `radio_bench_view` `radio_bench_refresh` `radio_meter` `radio_setting` `radio_test`、`radio_bench` | `sounddevice`（PortAudio） | WASAPIをC++で直接。実機が要る。使用頻度が低いので最後 |
| ~~記録確認ツールの起動~~ **済み** | `key_tool` ほか | （C++へ移した。ツール本体は6e） | — |

### 4.2 追随役を止める前の確認（実機）

C++コントローラー（`DCR_Receiver_cpp_controller.bat`）で、数日の通常運用をして確認する:
- 受信の開始・停止・帯域の切替（受信中も）、巡回、プロファイル・ゲイン・スケルチの変更
- 通知（通話の開始、受信の異常）が窓に出て音が鳴ること
- 使用状況・処理状況・IQ記録・ゲイン比較・チューナー（周波数補正）の画面
- 音声設定の変更（音量、聞き取りの補正、役割、保存先）が音声サービスに届くこと
- データ整理は、先に小さい日付1つで試す（自動削除は入れない）
- 追随役のCPUとメモリの測定（C++化の効果の確認）

### 4.3 手順

上の6つのうち、表の下の3つ（SDR検出、データ解析、帯域の管理）を先に移すと、追随役の出番は「ボコーダー一覧・ラジオベンチ・記録確認ツールの起動」だけになる。そのうえで追随役を「道具サービス」（必要なときだけ起動する小さなPythonプロセス）に縮め、常駐をやめる。完全な廃止は6c・6e の後。

4c〜4kが終わったら、追随役の起動をやめ、`follower_link` を外す。Pythonのコントローラー（`core/ui/controller.py` 3,500行）と `native_controller.py` を、通常の起動から外す（参照として残すかは、その時に決める）。
`DCR_Receiver.bat` の既定を、C++コントローラーに切り替える（その前に、数日の実使用）。

## 5. 段階6: 残りのプロセス

| 順 | 内容 | 規模・課題 |
|---|---|---|
| 6a | RFバックエンドの起動計画（`std_t98_30ch_multi_rf_backend.py --write-plan`）をC++へ | 1,712行のうち計画部分。計画JSONのバイト比較で試験 |
| 6b | **済み（2026-12-12）** `native_ui/launcher/launcher_main.cpp` → `bin/multireceiver_launcher.exe`。前のインスタンスの確認と終了（`find_native_instances` と `stop_holders` を `sdr_holders.cpp` に移し、`tests/test_controller_holders.py` でPythonと500通りで一致）、`pending/` の反映、コントローラーと窓の起動、窓を閉じたときのコントローラーの終了待ち。`DCR_Receiver.bat` の既定。`STD_T98_CONTROLLER=python` か `--mock` のときは、Pythonの起動役に引き渡す（Pythonのコントローラーは残してある） |
| 6c | 音声サービスをCへ（再生、録音、WAV、コーデックの選択、聞きやすさの調整、TOKUDER・RALCWI） | 最大。AMBE（`ambe_soft.c`）とTOKUDER（`tokuder_core.c`）はC済み。RALCWIのニューラル版はonnxruntimeのC APIが必要 |
| 6d | 秘話サービス | **済み（2026-12-12、既定はPython。`STD_T98_SECRET_NATIVE=1` で切り替え）**: `native_ui/secret/`（`secret_cracker.cpp` が `onnx_cracker.SecretCracker` の生放送の経路、`secret_service_main.cpp` がサービス本体。探索の核は `secret.c`、検証モデル `ambe2_hybrid.onnx` はonnxruntimeのC API）。`tests/test_secret_service_native.py` が、Pythonの `SecretCracker` と同じ要求列（系列つきの鍵、現在の鍵、キャッシュ、平文、ブロック不足）で、鍵・結果の種類・キャッシュ・状態を比べる |
| 6e | 記録確認ツール（Tk）を、C++の窓（ImGui）へ | 9,169行。画面ごとに分けて移す |

Pythonだけでしか動かないもの（記録しておく）: 音声エンジンの一覧と解析モジュール（`core.analysis.codec_comparison` / `ralcwi_comparison`）、ゲイン比較の解析、sounddevice。

## 6. 次回の最初の作業

1. 実機で4.2の確認を進める（C++コントローラーはメインで稼働中。2026-12-11 に 4i-5 まで反映）。
2. 4.3 の順に、SDR検出 → データ解析 → 帯域の管理 → `profile_tools` の表示をC++へ。

手順書きのメモ:
- 実機の確認は、動いているアプリを `find_native_instances` + `stop_previous` で止めてから、`controller_native.exe --ready-file %TEMP%\manual_ready.json --app-root D:\ai\DCR_Receiver\app` と、窓 `multireceiver_native.exe --connect 127.0.0.1:<port> --token <token>` を起動。
  PowerShellの `Start-Process -WindowStyle Hidden` で起動すると、窓が隠れたままになる（窓は普通に起動する）。
- 終わったら、通常の `DCR_Receiver.bat` で起動し直し、受信を開始する（`%TEMP%\claude_ctl.py 3 '{"action":"start"}'`、Bashから）。

## 7. 追随役の廃止（2026-12-13）

C++コントローラー（`controller_native.exe`）は、追随役のPythonプロセスを起動しなくなった（既定でオフ。`--follower` で従来どおり起動できる。比較用）。
- 追随役の状態キーは、すでにどれも使っていなかった（`take_follower_status` は、制御の成否の確認だけ）。Pythonコントローラーの要求93種は、`notice`（C++から追随役への内部の受け渡し）を除いて、すべてC++側に実装がある。`tests/test_controller_app.py` が、追随役なしで、Pythonコントローラーと同じ結果になることを確かめる。
- 追随役（Pythonの `StackSupervisor`）だけが持っていた、起動時の掃除（`housekeeping.tidy`: 古い `.pending` の通話、`%TEMP%` の残骸、大きくなった診断ログ）を、C++の `controller/housekeeping.*` に移した。`Supervisor::start` が背景で動かす。`tests/test_controller_housekeeping.py` がPython版と同じ結果になることを確かめる。
- 受信中に常駐するPythonは、なくなった。残るPythonは、受信の開始・帯域切替のたびに一瞬動くRFバックエンドの起動計画（6a）と、必要なときだけ動く補助（ラジオベンチ `radio_bench_service.py`、ボコーダー一覧 `vocoder_catalog.py`）。
- 追随役のコード（`follower_link`、`core/ui/follower_stack.py`、`native_controller.py`）は、参照として残してある。

## 8. 6a 済み: RFバックエンドの起動計画をC++へ（2026-12-13）

`native_ui/rfplan/`（`rf_plan.cpp` が `--write-plan` の計画JSON、`rf_firdes.cpp` がフィルタの設計、`plan_tool.cpp` → `native_uiinfplan_plan.exe`）。監督役（`supervisor.cpp`）は、RFバックエンドを起動する前の計画を、Pythonの `std_t98_30ch_multi_rf_backend.py --write-plan` ではなく `rfplan_plan.exe` で作る。受信の開始・帯域の切替のたびに動いていたPythonは、これで無くなった。
- 範囲: RTL-SDR、C前段とCチャンネルバンク、標準の復調、DQPSK/RTCM（固定の対象周波数と、`--dqpsk-scan` の確認用の枝。`dqpsk` の項。2026-12-13）（`_program_eligible` と同じ。HackRF・弱い局向け・両方式・2台受信・再生・リモートは、終了コード3＝「プログラムでは扱わない」で、従来のPythonのバックエンドが動く）。計画はSDRを開かない（開くのは `rf_backend.exe`）。
- 試験: `tests/test_rfplan_firdes.py`（フィルタ 13 件）、`tests/test_rfplan_plan.py`（同じコマンドラインを、Pythonの計画係——SDRを偽物にした `app/tools/plan_reference.py`——と突き合わせる。受信中の実際の引数を含む23通り、エラー・扱わない場合も）。
- `STD_T98_RF_PLANNER=python` で、Pythonの計画係に戻せる。`rfplan_plan.exe` が無いときも同じ。
- まだPythonが動く場面: HackRF・弱い局向け・両方式・2台受信などの受信（計画がPython）、ラジオベンチと音声エンジン一覧の補助。
