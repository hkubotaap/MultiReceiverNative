# 音声サービスのC++移植計画（段階6c）

`app/std_t98_multi_audio_service.py`（本体1,846行。読み込まれるPython全体は約86ファイル・約18,300行）を、`audio_service_native.exe` に置き換える。
2026-12-11 の調査と決定をまとめる。

## 1. 決定

| 項目 | 決定 | 理由・影響 |
|---|---|---|
| Pythonの予備経路（`voice_playback.py` 661行） | **残さない**（ユーザー決定） | Cの `playback_core` が引き受けない通話は、**消音して「未対応」と状態に出す**。録音（raw）は通常どおり残す |
| 音声出力 | **`waveOut`**（`pcm_player.c`）（ユーザー決定） | PortAudio（sounddevice）への依存を、音声サービスから外す。遅延特性が変わるので、聞こえ方は実機で確認する |
| AI雑音除去（DeepFilterNet3、onnxruntime） | **段階6d（秘話サービス）と一緒に、onnxruntimeのC APIでC++へ**。それまでは、C++版では「利用できません」と状態に出して無効（任意機能で、既定はオフ） | 秘話サービスもonnxruntimeのC APIが要るので、依存を1回で導入できる |
| 試験の方式 | **記録した入力列を、Python版とC++版に同じように与え、出力を比べる**（下の4節） | 主ループ全体の突き合わせが、今は無い。C部品ごとのテストは既にある |

## 2. 構成

```
protocol_service.exe ──(IPC/TCP: VoiceBurstPacket)──▶ audio_service_native.exe ──▶ waveOut
        │                                                │ ├─▶ recording（raw / edu / rec）
secret service ◀──(鍵要求)─────(鍵の結果)──────────────────┘ └─▶ status（RFと同じ状態ソケット）
settings(audio_settings.json) ──▶（0.5秒ごとに読み直す）
```

- 入力: `VoiceBurstPacket`（`ipc/message_schema.py` の復号をC++へ）。`ipc_tcp.c`（クライアントの接続とステータス発行）を使う。
- 設定: `audio_settings.json` を0.5秒ごとに読み直す（既存の `AudioSettingsFile` と同じ読み方）。
- 出力: ミキサー → 聞き取り補正（`listening_dsp.c`）→ `waveOut`。録音は `recording_*.c`。
- 秘話: 鍵要求と結果は、既存のUDS/TCPの経路のまま（段階6dまでは、Pythonの秘話サービスと話す）。

### 既にあるC部品（そのまま使う）
`playback_core.c`（AMBE+2の復号の核）、`listening_dsp.c`、`recording_*.c` `live_writer.c` `output_loop.c`、`pcm_queue.c`、`pcm_player.c`、`ipc_tcp.c`、`call_state.c`、`tokuder_core.c`、`library_*.c`、`repair_*.c`。

### 新しく書くもの
| 部分 | 元のPython | 行数 | 備考 |
|---|---|---|---|
| パケットの復号 | `ipc/message_schema.py` | 663の一部 | `VoiceBurstPacket`、`SecretCrackResultPacket` の復号と、秘話要求の符号化 |
| 主ループ、チャンネル管理 | 本体 | 約1,000 | 設定の反映、復号器の作り直し判定（`call_boundary`、`change_confirm`）、状態の発行 |
| ミキサー（`AudioOutputWorker`） | 本体 | 約800 | 優先・ミュート・ソロ・同時再生数・順次再生、遅延の計測。**振る舞いの細部が多い** |
| 録音ワーカー | `recordings.py` | 794 | C部品の組み合わせと設定 |
| TOKUDER | `tokuder_live.py` | 545 | 現状は別プロセス。`tokuder_core.c` との関係を最初に確認する |
| RALCWI | `independent_ralcwi`、`ralcwi_receiver`、`ralcwi_codec`、`ralcwi_preview`、`ralcwi_synth` | 約1,000 | `_ralcwi_v5Lc.dll` と符号表（`.npz`）。符号表の読み込み（`npz_reader.c` が既にある） |
| 聞き取り補正の設定 | `listening_enhance.py` | 282 | scipyは参照経路のみ。Cが使われる |
| 無線機の音声入力 | `radio_reference.py` | 440 | `sounddevice` の入力 → `waveIn`（WASAPIでも可） |
| 秘話リプレイ | `secret_replay.py` `pcm_replay.py` | 約290 | |
| 健全性ログ | `health_log.py` | 224 | 出力形式を合わせる |

### 移植しないもの
`voice_playback.py`（予備経路）、`core/analysis`（ボコーダー一覧用）、`vendor/ambe2`（Pythonの参照実装）、`core/rf`（コントローラー側にC++版がある）。

## 3. 進める順番

1. **骨組み（済み 2026-12-11）**: パケットの復号（`audio/voice_packets.cpp`。Pythonと全件一致）、IPCの接続（`audio/ipc_client.cpp`）、設定の読み直し（`audio/service_settings.cpp`: `AudioSettings.poll` と `manual_keys.csv` の読み込み、型の違う値の扱いまで60通りで一致）、状態の発行、停止（`--stop-file`）、`audio_service_native.exe` の骨組み。入力列の取り込み: Python版に `STD_T98_AUDIO_TAP=<ファイル>`（受信した音声パケットと鍵の結果を時刻つきで記録）、`app/tools/replay_voice_tap.py`（記録を、プロトコルサービスと秘話サービスの代わりに再生）。音は出さない。
2. **AMBE経路を端から端まで**（**2a 済み 2026-12-11: 復号の核**）: `audio/ambe_call.cpp` が、Cの復号の核（`playback_core.c`）、聞き取りDSP、受信統計、AMBE+2コーデック（`vendor/c/ambe2.c`、位相版）を静的ライブラリ `audio_dsp_c` にまとめて直接呼び、Pythonの `NativePlayback` とPCM・ペイロード・理由・AGCまで一致（25通りの通話、563バースト）。コーデックの表は `tools/export_playback_tables.py` が書き出す。BLASのddotは素の総和で置き換え（無音以外の実音声でのピッチ補間の一致は、手順3で記録を使って確認する）。**2b 済み: 補間と補填**（`audio/call_audio.cpp`: 8k→48kの補間は `listening_dsp_upsample` とフィルタ表で、損失バーストの補填は `_lost_frame_fill` と同じ。Pythonと一致、46件）。**2c 済み: 通話1件の録音ファイル**（`audio/call_recording.cpp`: `CallRecording` のrawヘッダ・edu行（Pythonの `json.dumps` と同じ書式）・WAV・`.pending` の公開と削除・`monitor/sync_<日付>.jsonl` の1行を、Pythonと**バイト一致**。60通り、保存22件、`record_keep`/`record_finalize` はCの関数）。**2d 済み: 録音の方針**（`audio/recording_manager.cpp`: 通話の区切り＝2秒の無音・局の変更・秘話/コーデック/ユーザーコードの2回連続の変化、同時録音数の上限と拒否、設定で録音をやめたときの扱い、`ChangeConfirm`。Pythonの `RecordingWorker`（スレッドつき）と、40通り・367件の録音・1,141ファイルでバイト一致）。**2e 済み: ライブのミキサー**（`audio/live_mixer.cpp`: チャンネルごとのジッタバッファ、プリフィルと0.25秒の吐き出し、上限による古い分の捨て、同時再生数の上限、ソロ・ミュート・優先の減衰、プレビューと通常の合流。Pythonの `AudioOutputWorker` の該当部分と、60通り・2,723回の描画（音声あり1,587回）でPCMとチャンネル集合が完全一致）。**2f 済み: 平文のAMBE経路がつながった**（`audio/channel_pipeline.cpp`: 欠落バーストの扱い、除外周波数、通話の開始・終了、局・モード・ユーザーの変化、復号、録音の受け渡し、補填、補間、ミキサー、チャンネル状態。`audio/wave_out.cpp`: `waveOut` のストリーム。`audio/recording_thread.cpp`: 録音のスレッドと待ち行列1000。`audio_service_native.exe` が、受け取った音声を鳴らし録音する。`STD_T98_AUDIO_PCM_DUMP=<ファイル>` で、スピーカーの代わりにファイルへ書く（試験用）。1チャンネルの通話を記録から流し、Pythonの復号・補間・混合とサンプル単位で一致）。**この段階で鳴らないもの（消音して理由を状態に出す）**: 秘話の通話（鍵が要る。手順6）、RALCWI（手順5）、TOKUDER（手順4）、再生スピーカーの選択（既定の出力のみ）。**2g 済み: 聞き取り補正**（`audio/listen_enhancer.cpp`: 雑音低減、ローカット／ハイカット、明瞭度、圧縮、ゲイン、リミッター。Cの `listening_dsp_noise` / `listening_dsp_chain` を直接呼び、設定値の丸めと係数の設計も移した。Pythonと30通りで完全一致。サービスでは、スピーカーが空いたときにチェーンを初期化する）。**2h 済み: 設定の反映と順次再生**（実機の設定が `playback_mode: sequential` なので必須。`LiveMixer` に、通話ごとに保存して作られた順に1件ずつ再生する経路〔`PcmReplayCall` 相当、モード切替時の移し替え、1.5秒の通話区切り、ソロ・ミュートの除外〕を追加し、Pythonと60通り〔順次24通り・音声あり641回・モード切替50通り〕で完全一致。サービスは毎周期、ソロ・ミュート・優先・減衰・プリフィル・同時再生数・再生モード・音量〔`speaker_agc` と `volume`、`voice_output` が切のとき0〕を反映する）。**再生スピーカー**: `speaker_device`（`名前|API`）を、`waveOut` の出力名と照合して選び、無ければ既定へ戻して5秒ごとに探す（`WaveOut::find_device`。**照合は実機の機器では未確認**）。**残り**: 健全性ログ、複数チャンネルの通し試験、実機での聞こえ方の確認。**注意**: 再生エンジン（`playback_engine`）の選択は、C++版では使えない（常に既定の復号器）。
3. **ミキサーの細部**: 優先・ミュート・ソロ・同時再生数の上限・順次再生・プリフィル・遅延の計測。
4. **TOKUDER**。
5. **RALCWI**（復号、軟判定の訂正、短い補間、試験合成、音程確認）。
6. **秘話リプレイ**（鍵の結果を受けての再生）。
7. **無線機の音声入力**、任意機能の残り。
8. **AI雑音除去**（6dと一緒に）。
9. 切り替え: `stack_specs.cpp` の `audio` プロセスを `audio_service_native.exe` に変え、`DCR_Receiver.bat` の既定にするのは、数日の実使用の後。

各段階で、既存のPython版を残したまま、環境変数（例: `STD_T98_AUDIO_NATIVE=1`）で切り替えられるようにし、実機で並べて確かめる。

## 4. 試験の方式

- **入力列の用意**: 受信済みの記録（`.t98raw`、`data/raw/<日付>/`）から、`VoiceBurstPacket` の列を作る道具を書く（プロトコルサービスが出す形と同じ）。実機で取った交信を、そのまま使える。
- **突き合わせの対象**（Python版とC++版に同じ列を与える）:
  1. 録音ファイル（raw、edu、rec）: **バイト一致**
  2. 出力デバイスの直前のPCM: **サンプル一致**（`waveOut` の代わりにファイルへ書く切り替えを両方に入れる）
  3. 状態の列（`channel_state`、`service_metrics` など）: **JSON一致**（時刻の揺れは、時計の差し込みで固定）
- **時計の差し込み**: 主ループの時刻の取得を差し替えられるようにして、再現できるようにする。
- 既にあるC部品のテスト（`test_native_*`、`test_*_native.py`）は、そのまま回帰試験になる。

## 5. リスクと確認事項

- **ミキサーの遅延特性**: PortAudio → `waveOut` で、バッファ長と遅延が変わる。プリフィル（`playback_buffer_frames`）の意味を保てるか、実機で聞いて確かめる。
- **TOKUDERの別プロセス**: 今は `subprocess` のワーカー。`tokuder_core.c` を直接呼べるなら、プロセスを減らせる。最初に確認する。
- **RALCWIの符号表**: メインにしかない未追跡ファイル（`app/vendor/ralcwi_v5L/*.npz`）に依存する。配布物に含まれる形を確認する。
- **秘話サービスとの接続**: 6dまでは、Python側と話す。要求・結果のパケット形式を、C++で正確に写す必要がある。
- **消音にする通話**: 予備経路をやめるので、Cが引き受けない通話の定義（形式の範囲）を、`playback_core.c` の「引き受けない」条件から洗い出す。

## 6. 録音の範囲（2026-12-11 の見積もり）

`CallRecording`（約230行）が、通話ごとに `raw/<日付>/*.t98raw`（ヘッダ48バイト＋バースト）、`edu/<日付>/*.jsonl`（1バーストにつき1行のJSON。キーの順序と書式がPythonの `json.dumps(ensure_ascii=False)` のとおり）、`rec/<日付>/*_live.wav`（8kHz、モノラル、16bit）を書く。最短時間やCRC率で選別する通話は、`.pending/` に書いてから、閉じるときに公開するか捨てる。閉じるときに `monitor/sync_<日付>.jsonl` へ1行足す。

`RecordingWorker`（約240行）は、別スレッドで要求（バースト、鍵の通知、設定）を受け、通話ごとの `CallRecording` を持つ。鍵が後から分かった秘話の通話は、**修復**（`repair_function`）で、録音済みのrawからWAVを作り直す。修復には、Cの部品（`repair_*.c`、`recording_lifecycle.c`、`idle_sessions.c`、`task_queue.c`、`recording_control.c`）がPythonのctypes経由で使われている。

方針（案）:
1. まず、**秘話でない通話の録音**（`CallRecording` の書き出しと、選別と、閉じる処理）を、Cの部品と直接つなぐ。ファイルのバイト一致で比べる（記録した受信列を、Python版とC++版に流す）。
2. 次に、`RecordingWorker` のスレッドと、鍵の通知（`note_key`）、修復を足す。
3. RALCWI・TOKUDERの録音（別のコーデックのWAV）は、手順4・5で。

## 7. RALCWI の調査結果（2026-12-12）

**実際の再生経路**: 設定 `ralcwi_ai_live` は既定でオン、PyTorchが使えるため、生放送のRALCWIは**ニューラルボコーダー v6**（`vocoders/ralcwi_ai`、`decoder.pt` 約62MB、隠れ層512・GRU3層・6ブロック）を、別プロセス `python -m ralcwi_ai stdio` で動かしている。符号表（`ralcwi_v5L_partial_20261118.npz`）の試験合成（Cの `_ralcwi_v5Lc.dll`）は、ニューラルが起動するまでの数秒間と、`ralcwi_ai_live` を切った場合だけ使う。

**C++へ移すもの**:
| 部分 | 元 | 方針 |
|---|---|---|
| 通話の流れ・秘話/データ境界・欠落 | `voice_playback._decode_ralcwi`、`ralcwi_receiver.LiveRalcwi` | 直接移す。Pythonと差分試験 |
| 1〜2ビット訂正・軟判定訂正（Chase） | `independent_ralcwi._Table` | 直接移す（符号表 `.npz` を `npz_reader.c` で読む） |
| 試験合成 | `_ralcwi_v5Lc.dll`（`ralcwi_model_create` と `ralcwi_synth_*`） | **そのままC++から呼ぶ**（`ModelData` 構造体に表を渡す） |
| ニューラルボコーダー v6 | `ralcwi_ai` の `wave_decoder`／`wave_model`（PyTorch） | **ONNXへ書き出し、onnxruntimeのC APIで動かす**（GRUの状態を入出力にする）。段階6d・AI雑音除去と同じ依存 |
| 音量調整・補間・録音 | 既存のC++部品 | 再利用 |

**前提の確認**: 同梱のPythonに `torch 2.14`、`onnx 1.23`、`onnxruntime 1.30` がある（書き出しと検証に使える）。符号表のnpzは、本番ツリーにはあるが、git管理外（`app/vendor/ralcwi_v5L/*.npz`）。

**進め方**: (1) ONNXの書き出しと、PyTorchとの出力一致（バーストごとの状態つき）、(2) onnxruntimeのC APIの導入（段階6dと共通）、(3) 通話の流れ・訂正・試験合成のC++化と差分試験、(4) 録音（RALCWIのWAV。`RecordingManager` は、今は `ralcwi` を録音しない）。

### 7.1 進捗（2026-12-12）: ONNXの書き出しと、C++からの実行（手順1・2）

- `app/tools/export_ralcwi_onnx.py` が v6 の `decoder.pt` から `ralcwi_packet.onnx`（約62MB、`vocoders/ralcwi_ai/tmp/wave_release_ja_v6/`、git管理外）を書き出す。1パケット（4サブフレーム）が1回の呼び出しで、GRUの状態 `(3,1,512)` と畳み込みの履歴 `(6,1,4,512)` を入出力にする。出力は8フレーム分のスペクトル（実部・虚部）。逆FFT・重ね合わせ・PCM丸めはONNXに含めず、C++側。
- `audio/ralcwi_neural.{hpp,cpp}`（`NeuralVocoder`）が onnxruntime.dll を実行時に読み込み（C API 30、ヘッダーは `vendor/onnxruntime/`、v1.30.0、MIT）、1パケット→640サンプルを返す。逆FFT（n_fft 320、Hann）と重ね合わせはPyTorch版と同じ式。`audio_ralcwi_neural.exe` は試験用。
- 照合: PyTorchの `stream_packet` と、ランダム120パケット・実通話3本（約1,500パケット）で、波形の最大差 約6e-7、int16では全サンプルの0.2%未満が1 LSBずれるだけ。`tests/test_ralcwi_neural_native.py`（PyTorchは別プロセス: `tools/ralcwi_neural_reference.py`）。
- 速度: 1スレッドで 1パケット 5.0ms（80msに対して約6%）。
- 特徴量（2026-12-12）: `audio/ralcwi_layout.{hpp,cpp}`（`RalcwiLayout`）が、`Layout.packet_features`／`packet_inputs`（ネットワークへの入力 4×321）と、96行の経験的パリティ検査（`Layout.unpack` の有効判定）をC++にした。配置は書き出しスクリプトが `ralcwi_layout.json`（チェックポイントの `layout`）として出す。実通話と、1ビット壊したパケットで、入力はビット単位で一致、検査結果もPython版と全パケットで一致。
- 通話の流れ（2026-12-12）: `audio/ralcwi_neural_call.{hpp,cpp}` の `RalcwiNeuralCall` が `ralcwi_ai.WaveDecoder` の流れ（欠落、紛失、パリティ不良で通話を区切る、通話の最初の240サンプルを無音にする、通話の尾の240サンプル）を、`RalcwiLiveCall` が `NeuralRalcwi.feed` の並び（訂正 → 通話 → 無音ゲート、最初のパケットは欠落数を無視、欠落は最大25）をC++にした。`NeuralVocoder::Stream` が通話ごとの状態で、onnxruntimeのセッションは全通話で共有する。
- 訂正と無音ゲート（同日）: `audio/ralcwi_front.{hpp,cpp}`。`RalcwiCorrector` は1〜2ビット訂正と軟判定（Chase）、`RalcwiSilenceGate` は無音スロットのミュート。どちらも符号配置JSONだけで動き、符号表の `.npz` は要らない（検査行列は符号配置と同じもの、2026-11-08に5万パケットで確認済み）。Pythonとの差分試験（`tests/test_ralcwi_neural_call_native.py`、参照は `tools/ralcwi_call_reference.py`）: 実通話の220パケットに1・2・多数ビットの破損と紛失を混ぜ、訂正のカウント、動作の並び、統計は完全一致、PCMは最大1 LSB。ゲートは出力の約1割のサンプルを変える入力で一致を確認。
- 生放送の経路（同日）: `audio/ralcwi_playback.{hpp,cpp}` の `RalcwiLive` が `LiveRalcwi`（通話の始まりと終わり: 2秒の空き、秘話の切り替わり、局の変わり）と `VoicePlayback._decode_ralcwi`（秘話・二次秘話の署名・通話識別待ち・データ・音声データ混在の境界、欠落数の扱い、音量の自動調整）をC++にした。`speech_agc.{hpp,cpp}` は `SpeechAgc` と `agc_params`（Cのカーネル `listening_dsp_speech`）。`RalcwiModels` が onnxruntime のセッション・符号配置・訂正器を、最初のRALCWIパケットで別スレッドに読み込む（PythonのワーカーがPyTorchを起動する数秒と同じ。読み込み中は「RALCWI（ニューラルボコーダー準備中）」で無音）。`ChannelPipeline` が RALCWI のバーストをこの経路に流し、録音と8→48 kHz補間（通話ごとに作り直す）とミキサーと状態へつなぐ。ファイルは `python/Lib/site-packages/onnxruntime/capi/onnxruntime.dll` と `vocoders/ralcwi_ai/tmp/wave_release_ja_v6/{ralcwi_packet.onnx,ralcwi_layout.json}`（環境変数 `STD_T98_ONNXRUNTIME_DLL`／`STD_T98_RALCWI_ONNX_DIR` で変えられる）。
  差分試験: `tests/test_ralcwi_live_native.py`（`LiveRalcwi` とニューラルのワーカーに対して、通常の通話、識別待ち、秘話、データ、混在、二次秘話の署名、局の変更、3秒の空き、欠落、不正な欠落値を並べた手順。理由・動作・長さは一致、PCMは音量調整なしで最大1、ありで最大4）と、`tests/test_audio_service_native.py` のサービス全体（RALCWIのバーストをソケットに流して、ニューラルの状態と再生ミックスを確認）。
- C++版で違うところ: ニューラルが読み込み終わるまでの数秒と、`ralcwi_ai_live` をオフにしたときは、試験合成の代わりに無音で理由を出す（試験合成 `_ralcwi_v5Lc.dll` は未移植）。`PacketRipple`（`ralcwi_ripple_fix`、既定オフ）は未対応。`VoicePlayback` が持つ受信品質の集計（`reception.observe`、`crc_window`）は、RALCWIの音には影響しないため移していない。
- 録音（同日）: `CallRecording` がRALCWIの通話を書く（名前に `_ralcwi`、rawヘッダーのコーデック1、`ralcwi_decode` が真のときだけ `_live.wav` を作り、通話ごとに自分のデコーダー `RalcwiCallPlayback` で復号する。Pythonの `CallRecording` と同じで、再生用の音は使わない）。EDUの各行の `playback` には、Pythonと同じ並びと値のデコーダーの記録（`pcm_actions`、`packets`、`corrected` など）が入る。`RecordingManager` は `ralcwi_models` を持ち、設定の `ralcwi_decode`／`ralcwi_synth` を `RecordingPolicy` に渡す。サービスは起動時にニューラルの読み込みを始める（Pythonはワーカーを最初に使うときに起動する）ので、最初の通話が「準備中」で無音になることを避けられる。
  差分試験: `tests/test_ralcwi_recording_native.py`（`CallRecording` とニューラルのワーカーに対して、欠落、データ、不正な欠落値、信頼できない制御、破損パケットを混ぜた通話。raw と EDU はバイト一致、WAVは最大1 LSB。`ralcwi_decode` が偽のときはWAVなし）と、`tests/test_audio_service_native.py` のサービス全体（RALCWIの通話が `raw` と `rec` に残る）。
- 未着手: 試験合成（`ralcwi_synth` の録音を含む。C++版は録音のplaybackに `error` を入れてWAVを作らない）、`PacketRipple`、TOKUDERの再生、録音の修復・ワーカー（`note_key` など）、AI雑音除去。

## 8. TOKUDER（STD-T99）の再生（2026-12-12）

`audio/tokuder_live.{hpp,cpp}` が `core/audio/tokuder_live.py`（`Decoder`・`LiveTokuder`）をC++にした。復号そのものは、もうCにある部品を直接呼ぶ（Pythonから呼んでいたのと同じ関数）: `t99_core.c`（フレームの解析、通話の識別、TCH符号）と `tokuder_core.c`（ニューラルデコーダー、重みは `vocoders/tokuder/tokuder48_causal_v1.tkw`、`TOKUDER_WEIGHTS` で変えられる）。CMakeでは静的ライブラリ `tokuder_c`（`protocol_core.c`・`t99_core.c`・`tokuder_core.c`）として `audio_service_core` につなぐ。

- `TokuderDecoder`: 別スレッドの復号（`submit` は待たない、結果はチャンネルごとに集める）。続けて来た同じ通話のpushは1回にまとめ、通話の終わりは尾を出して `Event` で知らせる。モデルは最初の仕事で読み込み、失敗したら30秒後に読み直す。
- `LiveTokuder`: 2秒の空きで新しい通話、局が変わったら新しい通話、欠落フレームと FACCH の半分は直前のビットを繰り返す消去、制御だけのフレームか0.3秒の空きで区間を閉じる、状態の文、通話の識別（`call_quality` が録音の品質に `t99` を足す）、通話ごとの8→48 kHz補間。
- `ChannelPipeline`: 設定の `channel_codecs` が `tokuder` のチャンネルのバーストを、AMBE・RALCWIの経路に入れずにここへ流し、録音（`CallRecording` は元からTOKUDER対応）・補間・ミキサー・状態へつなぐ。idle の1ターンごとに、まだ出ていない音を再生する。除外した周波数・AMBE・RALCWIのバーストでは、そのチャンネルのTOKUDERの通話を捨てる。
- 差分試験: `tests/test_tokuder_live_native.py`（ARIB 4.1-E1の試験信号で、通話、欠落、欠落が多すぎる、フレームなし、終話、二つ目の通話、別チャンネルの同時通話、空きを並べた手順。`LiveTokuder` と、状態の文、通話の識別、各チャンネルが聞いた音の全体を比べる）と、`tests/test_audio_service_native.py` のサービス全体（`raw` コーデック2、`_tokuder_live.wav`、再生ミックス）。
- 見つけた不具合: 復号する行が0件の仕事（通話の終わりだけ）で、空の `std::vector` のポインターがヌルになり、C側の `tk_stream_push` が拒否した。ヌルを渡さないようにした。
- Python版と違う点: モデルを先に読み込む `prepare` は、最初の仕事まで呼ばない（Cのモデルは軽い）。PyTorchのワーカー（`DCR_TOKUDER_NATIVE=0`）はC++版にない（その設定では「DCR_TOKUDER_NATIVE=0」と状態に出して復号しない）。

## 9. 秘話: 鍵の探索と、録音への鍵の通知（2026-12-12、手順6の1段目）

`audio/secret_state.{hpp,cpp}` の `SecretChannelState` が、サービス本体の `SecretChannelState`・`_start_secret_session`・`_stop_secret_session`・`_maybe_send_secret_request` をC++にした（チャンネルごとのセッション番号、直近の良いバーストの窓、最初の要求は5バースト、再確認は10バースト後で窓が10そろったとき）。

- `ChannelPipeline`: 秘話の通話が始まるとセッションを始め（状態「Collecting」）、FECが全ブロック良く、制御が信頼でき、モードが3で、欠落が無いバーストだけを窓に入れ、それ以外は窓を空にする。要求の時期が来たら秘話サービスへ送る（状態「Search Pending」）。手動の鍵があるときは送らない。新しい通話は、セッション番号を進めて鍵を忘れる。通話の鍵は、手動の鍵、なければ見つかった鍵。録音には、鍵とセッション番号を付ける（平文の通話にもセッション番号は付く）。
- 結果: `secret_result` が、録音に鍵を知らせ（`RecordingThread::note_key` → `RecordingManager::note_key`: 同じセッションの開いている録音の鍵を更新する）、セッションが合えば保留を解いて鍵を覚え、状態に「Replaying from start」（鍵が見つかったとき）または「Key required」と、結果の種類（Search Miss／Current Key Verified／Global Cache Hit／Full Search Hit）を出す。
- `playback_core.c` に `t98pb_fec`（4ブロックをハードFECに通した2450ビット列と、悪いブロックが無いか）を足した。Pythonは検索の窓のために、復号とは別にFECをかけている。
- 接続: `STD_T98_MULTI_SECRET_REQUEST_SOCKET`（要求）と `STD_T98_MULTI_SECRET_RESULT_SOCKET`（結果）。
- 試験: `tests/test_audio_service_native.py` の鍵探索（実バーストを流し、偽の秘話サービスに届く要求を、Pythonの `_maybe_send_secret_request` を同じバーストで動かした結果と比べる。FECが悪いバーストで窓が空になる場合も含む）。
- まだ無いもの: 鍵が見つかった通話のスピーカー再生（リプレイ、2段目）と、閉じた録音を鍵で直す処理（3段目）。それまでは、秘話の通話は、鍵があっても消音のまま（状態は「Replaying from start」と出るが、まだ鳴らない）。

### 9.1 秘話: 閉じた録音を鍵で直す（2026-12-12、手順6の2段目）

`audio/recording_repair.{hpp,cpp}` が `core/audio/recording_repair.py`（`repair_key_waiting_wav`、`RecordingRepairWorker`）と `repair_execution.reference` をC++にした。RAWは変えず、WAVとEDUを、鍵で復号し直したものに置き換える。

- `repair_key_waiting_wav`: 鍵の検査（0と範囲外は断る）、3ファイルの更新時刻の記録、WAVの長さ（8 kHz・16ビット・モノラル）、同じフォルダの一時ファイル（WAV・EDU・退避用）、EDUを1行ずつ読み、フレームの行ごとにRAWの36バイトを `AmbeCall`（秘話の通話として、鍵つき）で復号する。1バーストは640サンプルで、`UNAVAILABLE` があれば失敗にする。行の `playback` を `{actions, reason, scope: "saved_pcm", key_restored: true}` に置き換え、元の `playback`（または既にある `capture_playback`）を `capture_playback` に残す。出力はCの `repair_output`（ジョブの検査つき: RAWの余り、WAVの長さとの一致）、公開はCの `repair_publish`（WAVを退避してから置き換え、EDUが失敗したら戻す）。どのバーストも鍵を待っていなかったら、何も変えず偽を返す。録音が処理中に変わっていたら失敗にする。
- `RecordingRepairWorker`: 専用のスレッドで1件ずつ（待ちは128件まで、満杯のときは通知してRAWと現在のWAVを残す）。失敗は「録音WAVの再復号に失敗しました (名前): 理由」と知らせ、続ける。
- `RecordingManager`: 録音を閉じたとき `repair_route` と同じに分ける（AMBE+2・保存された・鍵を待った・秘話のヘッダーのとき、鍵があればすぐ直す、なければセッションがあるときだけ待たせる）。待たせた録音は (チャンネル, セッション) ごとに持ち、120秒か、256セッションを超えたときに捨てる（`RepairWait.expire` と同じ）。鍵の通知（`note_key`）が届くと、そのセッションの待たせた録音の鍵を決めて直す。
- `audio_dsp_c` に `repair_output.c`・`repair_publish.c`・`repair_sources.c`・`repair_stages.c` を足した（Pythonの `listening_dsp.dll` が持っていたCの部品）。
- 試験: `tests/test_recording_repair_native.py`（Pythonの `repair_key_waiting_wav` と同じ録音を直して、WAVとEDUをバイトで比べる。3通りの設定。鍵を待たなかった通話は変わらない。鍵が不正、WAVの長さが合わない、秘話でないRAWは断って何も変えない）と、`tests/test_audio_service_native.py` のサービス全体（秘話の通話を録音して閉じ、秘話サービスの結果が届くと、EDUの全行が `key_restored` になりWAVが置き換わる。RAWは変わらず、一時ファイルも残らない）。
- Pythonとの違い: 復号を `LivePlayback`（Cの核が引き受けなければ `VoicePlayback` に引き継ぐ）ではなくCの核だけで行う。核が引き受けないバーストがあれば、その録音の修復は失敗にして、元のファイルを残す。
- まだ無いもの: 鍵が見つかった通話のスピーカー再生（リプレイ）は、次の 9.2 で入った。

### 9.2 秘話: 鍵が見つかった通話を、先頭から再生する（2026-12-12、手順6の3段目）

`audio/secret_replay.{hpp,cpp}` の `SecretReplayCall` が `core/audio/secret_replay.py` をC++にした。通話のバーストを、通話の最初から溜めておき、鍵が分かったら、スピーカーの速さで、鍵つきで復号して流す（状態「Replaying from start」）。復号器は録音に使う生放送用のものとは別（自分の `AmbeCall` と補間器を持ち、履歴を順番どおりに復号する）。

- 状態: 鍵（見つかったときだけ、範囲が正しければ）、秘話か、保留中の検索、閉じたか、終わったか。`ready`（秘話で、鍵があり、未再生のバーストがある）、`playable`（既定は、準備ができたらすぐ。設定 `secret_live_buffer` が真のときは、プレフィル分がたまるか、通話が静かになる・終わるまで待つ）。`secret_live_buffer` が真で `fill_lost_frames` も真のときは、欠落したバーストを隠す音（最大12バースト）を、80ミリ秒ずつ、その前に流す。
- `LiveMixer`: スピーカーの予定表に、保存された通話（順次再生）と同じ列で、`SecretReplayCall` も入る（`enqueue_secret`）。通話が終わった（閉じた、または終わって再生できるものが無い）ら外す。順次再生のときは、通話が1つずつ順番に流れる。ジッターバッファーを使う通話は、最後の一片を出したら、次の前に溜め直す（`PcmReplayCall` にも、Pythonと同じに入れた）。
- `ChannelPipeline`: 通話が始まるたびに新しい履歴を作り（前の履歴は終わりにする）、通話が秘話か、まだ分からない間は、バーストを履歴に足す（平文と分かったら閉じる）。秘話のセッションが始まると、履歴をそのセッション番号に登録し、鍵探索の要求を送ると保留中にし、鍵が決まる（手動の鍵、または結果）たびに履歴へ渡して予定表に載せる。結果が来たら、そのセッションの履歴の保留を解く。2秒バーストが無い通話の履歴は終わりにする。
- 見つけた不具合: サービスのループから `ChannelPipeline::idle()` が一度も呼ばれていなかった（TOKUDERの終わりの音、RALCWIの通話の終了処理、新しいリプレイの終わりの判定が動いていなかった）。ループから毎回呼ぶようにした。
- 試験: `tests/test_audio_service_native.py`（鍵が分かるまで何も鳴らない。結果が届くと、通話が先頭から鳴り、再生ミックスが、Pythonの `SecretReplayCall` が同じバーストを復号・補間・ミックスしたものと、サンプル単位で一致する）、`tests/test_audio_mixer_native.py`（既存の60件。ミキサーの変更でも一致のまま）。
- まだ無いもの: 通話ごとの健全性の記録（`note_secret_arrival`。音には影響しない）。

## 10. 健全性ログ（2026-12-12）

`audio/health_log.{hpp,cpp}` の `HealthLog`・`CpuSampler` が `core/audio/health_log.py` をC++にした。10秒ごとに、音の途切れ（`dry_late`: バッファが空になったのに次のバーストが遅れて届いた、`dry_rf`: 無線で失われた）、`late_gaps`、`deliver_max`／`deliver_late`（RFバックエンドが作ってから音声サービスに届くまでの遅れ）、`under`（サウンドカードの底つき）、`trim`（待ち行列からの捨て）、CPU（`std-t98-pids.json` の各プロセスと全体）を `%TEMP%/std-t98-audio-health.log` に足す。何もなければ1分に1行の心拍。行の終わりに、Pythonと同じ `ready=`、`prep_max=`、`mem_free=` を足す（`ready` は、C++版では描画待ちの列がないので、再生待ちの音があるかどうかの0／1）。

- つなぎ: `LiveMixer::on_ran_dry`（ジッターバッファーが空になったとき、順次再生・秘話リプレイが次を溜め直すとき）、`LiveMixer::in_buffer`、`ChannelPipelineSinks::arrival`／`delivery`（AMBEの生放送、TOKUDER、RALCWI、鍵が見つかった秘話の通話）。`rf_ns` は Python 3.12 の `time.monotonic_ns`（`GetTickCount64`）と同じ時計。
- 試験: `tests/test_audio_health_native.py`（乱数の出来事の列40通りを、`AudioHealthLog` とC++に流し、時刻以外の全行が一致。ファイルへの追記はCRLFまで同じ）。サービス全体を動かすと、`ready=…` つきの行が実際に書かれる。
- Pythonと違う点: 「output …」の行（選んだ出力の記録）は、まだ書かない。

## 11. AI雑音除去（2026-12-12）

`audio/deepfilter.{hpp,cpp}` の `DeepFilterModel`・`DeepFilter` が `core/audio/deepfilter.DeepFilter`（DeepFilterNet3、48 kHz、10 ms ごと）をC++にした。onnxruntimeのC APIで `app/vendor/deepfilternet/denoiser_model.onnx`（`STD_T98_DEEPFILTER_MODEL` で変えられる）を動かす。小さい音は、モデルが雑音と見なして消すので、先に話し声の大きさまで持ち上げ（最大+40 dB、最も大きい20 msで決め、ゆっくり戻る）、出力で同じ利得を戻す。出力は入力と同じ長さで、30 ms＋1ホップ遅れる。スピーカーが静かになったときは `flush` で、モデルの中に残った約40 msを出す（Python版の `_denoise_tail`）。

- サービス: 設定 `ai_denoise` がオンになると、モデルを別スレッドで読み込む（読み込み中は雑音除去なしのまま）。オフにすると捨てる。読み込みに失敗したら、標準エラーに出して、設定を切り替えるまで再試行しない。ミキサーの `denoise` は、AI雑音除去 → 聞き取り補正の順（Python版と同じ）。
- 試験: `tests/test_deepfilter_native.py`（音量・ブロック長・途中のflushを変えた6通りで、Python版と1 LSB以内〜2 LSB以内で一致）、`tests/test_audio_service_native.py` のサービス全体（オンにすると混合が変わり、スピーカーが静かになると尾の分だけ長くなる）。
- Python版との違い: 読み込みの失敗は状態には出さない（標準エラーのみ）。オフライン処理（`OfflineDenoiser`、記録確認ツール用）は音声サービスのものではないので移していない。
