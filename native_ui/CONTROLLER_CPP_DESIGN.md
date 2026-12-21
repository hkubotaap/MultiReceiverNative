# C++コントローラーの設計 — 2026-12-05（草案、決定待ちの項目あり）

目的: Python製コントローラー（`app/core/ui/controller.py` 3,459行 + `core/pipeline/stack_supervisor.py` 1,126行 +
`multi_stack_dashboard.py` 268行 + アプリ層）を、C++の実行ファイルに置き換え、受信画面の動作からPythonをなくす。
受信サービスのうち、RF（`rf_backend.exe`）とプロトコル（`protocol_service.exe`）はすでにC。音声サービスと秘話サービスはPython。
この文書は、コントローラーだけを扱う。

## 1. 現状（事実）

```
multireceiver_native.exe (C++ / ImGui)  ←TCP(127.0.0.1, token)→  native_controller.py (Python, Controller + ControllerServer)
                                                                        │ 起動・停止・制御 (StackSupervisor, DeferredBackend)
                                                                        ├─ rf_backend.exe        ─┐
                                                                        ├─ protocol_service.exe   ├─ 状態(StatusPacket)をコントローラーの
                                                                        ├─ std_t98_multi_audio_service.py   │   状態サーバー(TCP)へ送る
                                                                        └─ std_t98_multi_secret_service.py ─┘
```

- 画面との通信: 4バイト長 + 1バイト種別 + 本体。種別1: JSON（画面→コントローラーは要求、コントローラー→画面は全状態 `status`）、
  種別2以降: 表示フレーム（バイナリの `snapshot`）、アイパターン。最初の1通がトークン。画面側は `ControllerClient`（102行、nlohmann/json）。
- コントローラー内部: 1つの所有者ループ（`Controller.run`、100 ms周期）が、要求（`enqueue`）の実行、`_poll`（サービスの状態の取り込み、
  通知、IQトリガー、見張り、利用状況、性能、フレームの組み立て）を直列に行う。ソケットの読み書きは別スレッド。
- サービスの状態: 各サービスが、StatusPacket（`ipc/message_schema.py`）をコントローラーの状態サーバーへ送る。
  `StatusAggregator.apply_packet` が、チャンネルの表示（`ChannelView`）、スペクトル、周波数ずれ、IQ記録、アイパターン、DQPSK、
  性能の計測などへ畳み込む。`frame_from_aggregator` と `encode_snapshot` が、画面へ送る表示フレームを作る。
- 起動・停止: `StackSupervisor`（プロセスの仕様、バックエンドの計画、プログラム選択、制御メッセージ、死活、停止の連鎖）。
- 設定: `Preferences`（レジストリ互換のJSON）、プロファイル（TOML）、受信方式。いずれも、設定保存はすでにC（`settings_store.c`）。

## 2. すでにCにある部品（再利用する）

`protocol_core`（T99、通話状態、許可ルール、通話ログ、受信品質、レポート、稼働率、整理の走査、巡回・通知・見張り、接続設定）、
`settings_store`（設定とキーの保存）、`display_codec`（表示フレームの符号化）、`ipc_tcp.c` / `ipc_framing.c`（TCPとフレーム）、
`ipc_status_publish`（状態の送信側）、`rf_backend.exe` の計画（`--write-plan`、今はPythonの計画作成が必要）。

## 3. 構成案

実行ファイル `controller_native.exe`（C++17、Winsock、nlohmann/json、Qtなし）。画面との通信は**今のまま**（画面は変更しない）。

| 層 | 役割 | 元のPython |
|---|---|---|
| 状態サーバー | サービスからのTCP接続を受け、StatusPacketをデコードして集約へ | `_tcp.py`、`message_schema.py` |
| 集約（Aggregator） | チャンネル・プロセス・スペクトル・計測などの状態 | `StatusAggregator`、`multi_stack_dashboard.py` |
| 表示フレーム | 集約から画面用のフレーム・アイパターンを作る | `frame_from_aggregator`、`encode_snapshot` |
| 監督（Supervisor） | プロセスの仕様、起動・停止・死活、制御メッセージ（帯域・ゲイン・スケルチ・IQ記録・アイ） | `StackSupervisor`、`DeferredBackend` |
| 所有者ループ | 要求の受付（アクション表）と、100 ms周期の処理 | `Controller.run/_apply/_poll` |
| 機能部品 | 利用状況、通知、巡回、見張り、性能、比較、整理、レポート、プロファイル、受信方式 | `Controller._*` と `app/*.py`（一部はCで済み） |
| 設定 | 設定、プロファイル、帯域の定義 | `Preferences`、`profile_store`、`reception_plan` |
| 画面側の窓口 | 画面との接続、状態・フレームの配信（合体と間引き） | `ControllerServer` |

スレッド: 所有者ループ1つが状態を所有する（今と同じ）。ソケットの読み書きと、ファイルを読む重い処理（ログ、整理、レポート）は別スレッドで、
結果をキューで所有者へ渡す。画面側の配信は、最新の状態の写しを送る（途中の状態は捨てる）。

## 4. 移行の進め方（案）

制約: 受信は実機で動いており、止めたくない。Pythonコントローラーを既定のまま、C++の版を切り替えて試せること。

| 段階 | 内容 | 確認 |
|---|---|---|
| 0 | 記録と再生の道具: Pythonコントローラーの状態サーバーに、受け取ったパケット（時刻付き）をファイルへ記録する口を足す。画面→コントローラーの要求と、コントローラー→画面のパケットも記録する | 実機で記録を取る |
| 1 | 集約と表示フレーム: 記録したパケットを再生し、Pythonの集約・フレームとC++の結果を、バイト単位で比べる | 記録の再生で一致 |
| 2 | 監督: プロセスの起動・停止・制御メッセージ。サービスの起動引数を、Pythonの計画作成と同じにする | 起動引数・制御メッセージの一致、実機で起動・停止 |
| 3 | 最小のコントローラー: 起動・停止、帯域、ゲイン、スケルチ、状態の配信。画面から切り替えて使える（`--controller native`） | 実機で受信と画面表示 |
| 4 | 機能部品の移植（利用状況→通知・巡回・見張り→性能・比較→その他）。1つ移すごとに、Pythonとの比較と実機確認 | 部品ごと |
| 5 | Pythonコントローラーを外し、起動も含めてPython不要にする | 全体の通し確認 |

3までの間、移していない要求は、Pythonコントローラーへ渡す方法（下の「共存」）か、まだ画面で使えないものとして扱う。

### 共存の方法（決定が必要）

- **案A: Pythonを追随役にする。** 段階3でC++がスタックを所有し、Pythonコントローラーは、C++から集約の状態（JSON、最大10回/秒）を受けて、
  まだ移していない機能（利用状況、性能など）だけを動かす。画面は、C++と話し、移していない要求はC++がPythonへ転送する。
  機能を1つ移すごとに、Pythonの担当が減る。最後にPythonを外す。
- **案B: 機能から先に移す。** Pythonがスタックを所有したまま、機能部品をC++へ移す。ただし、機能が必要とする集約の状態は、Python側にあり、
  毎回の受け渡しが重い（今回のctypesの結果と同じ）。
- **案C: 一括。** 段階5までを、Pythonコントローラーを止めたまま作り、完成後に切り替える。途中で実機の確認ができない。

案Aを推奨する。案Bは性能の面で不利、案Cは実機で確認できないまま大きく作る危険がある。

### 置き場所（決定が必要）

- **画面とは別プロセス（推奨）:** 画面の描画スレッドを、コントローラーの処理から分離でき、今の通信を変えずに済む。画面が落ちても受信は続く（今と同じ）。
- 画面のプロセスの中: プロセスが1つ減るが、画面の障害が受信に及ぶ。

## 5. 検証の方法

- 記録した実機のパケット列（サービスが送る状態、画面の要求）を再生して、Pythonの集約・フレーム・状態JSONと比べる（段階0〜2）。
- 状態JSONは、キーの順序以外が一致することを確認する。表示フレームは、バイト一致。
- 機能部品は、これまでと同じく、乱数・実データでPythonと突き合わせる。
- 通しの確認: `--controller native` で実機の受信を一定時間（数時間）動かし、通話の記録・音声・画面表示・停止を、Pythonコントローラーと並べて見る。

## 6. 規模と危険（概算）

- 段階0〜3: 状態サーバー、集約、フレーム、監督、所有者ループ、画面の窓口。Python約5,000行分（コントローラーの受信まわりと監督）。
- 段階4: 機能部品。残りのPython約8,000行分のうち、すでにCにした部分を除く。
- 危険: (1) サービスの起動引数と制御メッセージの細かい挙動の取りこぼし、(2) 状態JSONの互換、(3) 実機でしか出ない停止・再接続の順序。
  対策は、段階0の記録と再生、段階ごとの実機確認、既定をPythonに残すこと。
- 音声サービス・秘話サービスはPythonのまま残る（この設計の対象外）。コントローラーがPythonのプロセスを起動するのではなく、
  起動コマンドとして扱う。これらのC化は別の作業。

## 7. 決定（2026-12-05）

1. 共存の方法: **案A（Pythonを追随役に）**。
2. 置き場所: **画面とは別プロセス**（`controller_native.exe`）。画面との通信は変えない。
3. 段階0（通信の記録の口）: 実装した。

## 8. 段階0: 通信の記録（実装済み）

`core/pipeline/stream_recorder.py`。環境変数 `STD_T98_STREAM_RECORD=<ファイル>` を付けてコントローラーを起動すると、次を時刻付きで追記する。
付けなければ何もしない（呼び出しの先頭で戻る）。

| 種別 | 内容 | 記録する場所 |
|---|---|---|
| 1 `SERVICE_STATUS` | サービスが送ったStatusPacketの本体 | `StackSupervisor.poll` |
| 2 `UI_REQUEST` | 画面の要求（JSON） | `Controller.enqueue` |
| 3 `UI_STATUS` | 画面へ送った状態JSON | `Controller._publish_status` |
| 4 `UI_SNAPSHOT` | 画面へ送った表示フレーム | `Controller._publish_frame` |
| 5 `UI_EYE` | 画面へ送ったアイパターン | 同 `_publish_eye` |

ファイルは `T98STRM1
` の後に、`<d 開始からの秒><B 種別><I 長さ>` + 本体 の並び。`read_records(path)` で読める。
`app/tests/test_stream_recorder.py`。使い方: `STD_T98_STREAM_RECORD=D:i\DCR_Receiver\diagnostics\stream\<名前>.bin` を付けて起動する。

次: 実機で記録を取り、段階1（集約と表示フレームのC++実装を、記録の再生で比べる）に進む。

## 9. 段階1a: 集約（実装済み）

`native_ui/controller/`（CMakeの `controller_core` と `controller_replay`）。

- `aggregator.hpp/.cpp`: `StatusPacket` の復号（24バイトのヘッダ）、`ChannelView`・`ProcessView`、`Aggregator::apply_packet`
  （`StatusAggregator.apply_packet` と同じ順序の判定）、`note_report`（サービスが送ったらRUNNINGにする、`StackSupervisor.poll` の一部）、`dump`。
  値はJSONのまま持つ（サービスが何を送っても、Pythonと同じに比べるため）。
- `replay_tool.cpp`: 記録（種別1）を、記録した時刻で再生して、各パケットが状態を変えたかと、N件ごと・最後の状態をJSONで出す。
- `app/tools/replay_aggregator.py`: 同じ再生をPythonの集約で行う基準。時刻は記録の秒（monotonic）と 1.7e9+秒（wall）。
- `app/tests/test_controller_aggregator.py`: 人工のパケット列（全種類、不正なパケット、型の違い、数字の文字列など）8通りの並びと、
  実機の記録（3,122パケット、状態を変えたもの1,577、チャンネル19）で、変化の有無と全状態が一致。

違い（Pythonが例外を出す入力）: JSONの配列など、オブジェクトでないペイロードは、Pythonの集約は例外を出し、C++は読み飛ばす
（比べるときは「変更なし」として扱う）。数字のbool（`True`）は、C++は数として扱わない。

次: 段階1b（表示フレームの組み立て: `frame_from_aggregator`、`encode_snapshot`）。

## 10. 段階1b: 表示フレーム（実装済み）

`native_ui/controller/frame.hpp/.cpp`: `cell_from_channel`（チャンネルの状態から表示のセルへ：モード、再生、暗号、CRC、SACCHの文字列、鍵の書式）、
`decode_spectrum`（base64のfloat16 → float32、厳密なbase64）、`frame_from_aggregator`、`encode_snapshot`（v3の表示トレース：
ヘッダ40、チャンネル44×N、時刻8、セル28＋詳細1033 ×N、スペクトル）、`read_snapshot_channels`。Pythonが例外を出す入力は、フレームを作らない（nullopt）。

`controller_replay` に `--frames`（記録された表示フレームを、再生した状態から作り直して、バイトで比べる。時刻差が出る「経過秒」の
フィールドだけ除く）と `--final-frame <spec>`（最後の状態から1枚作って出す）を足した。再生は、画面の「開始」「停止」の要求で
集約を作り直す（コントローラーが監督を作り直すため）。

結果:
- 実機の記録: 表示フレーム1,050個（停止中の2個を含む）が、すべてバイト一致。
- 人工: 12種類のモード、SACCHの有無、暗号、鍵、CRCの範囲外、再生の境界（1.5秒）、確認済み・未確認の文字列、長すぎる表示、
  スペクトルの不正・短い・平らな場合、チャンネル数の上限を、Pythonとバイト一致（`test_controller_aggregator.py`、6件）。

次: 段階2（監督：プロセスの仕様、起動・停止・死活、制御メッセージ）。

## 11. 段階2: 監督（調査と、2aの実装）

### 調べて分かったこと（`stack_supervisor.py` 1,126行）

- **起動するもの**: `protocol`（`protocol_service.exe`）、`secret`（Python、鍵の探索に onnxruntime とモデルが要る）、`audio`（Python）、
  `backend`（`rf_backend.exe`）。`backend` は、まず**Pythonの計画作成**（`std_t98_30ch_multi_rf_backend.py --write-plan`：SDRを開いて設定し、
  フィルターを設計して、計画のJSONを書く）を走らせ、成功したら `rf_backend.exe` に計画を渡して起動する（`DeferredBackend`）。
  → C++の監督も、計画の作成にPythonが要る。計画作成のC++化は別の大きな作業（`backend_config`、`reception_plan`、フィルター設計）。
- **Pythonの探索**: サービス用・バックエンド用のPythonを、候補から探し、各候補で import を試す（`IMPORT_CHECK`、1回約1秒）。
- **ソケット**: 状態（サービス→コントローラー）と制御（コントローラー→バックエンド）は、WindowsではTCP（`127.0.0.1:ポート`）。
  `UdsSeqpacketReceiver` / `Server`（`ipc/transport/_tcp.py`）。環境変数 `STD_T98_MULTI_*_SOCKET` で、サービスに知らせる。
- **起動の細部**: 環境変数 `PYTHONUNBUFFERED=1`、作業フォルダ＝スクリプトのフォルダ、出力は一時ログへ（失敗時の説明に末尾を使う）、
  `CREATE_NO_WINDOW`、優先度（backend＝HIGH、audio＝ABOVE_NORMAL）、親が終わると子も終わるジョブオブジェクト、PIDファイル。
- **死活**: 子が終わったら `exit_message`（終了コードとログの末尾）。`backend` は、5秒間状態が来なければ `STALLED`。
- **停止**: 音声停止用のフォルダに `stop` ファイルを置き、audio（と、DQPSK時の backend）が自分で閉じるのを最大10秒待つ → 状態・制御ソケットを閉じる →
  子を終了（5秒待ち、まだなら強制）。
- **制御メッセージ**: 10種類（スケルチ、ゲイン、HackRFゲイン、IQ補正、周波数自動、自動ゲインの設定、通話チャンネル、アイチャンネル、帯域、IQ記録）。

### 2a 制御メッセージの符号化（実装済み）

`native_ui/controller/control_packets.hpp/.cpp` と `controller_control`（JSONの制御を読んで16進で出す道具）。Pythonが例外を出す入力
（範囲外、型の違い、桁あふれ）は、C++も「なし」にする。`app/tests/test_controller_control.py`: 66通りの手作りと、乱数3,000通りが、
Python（`ipc/message_schema.Control*Packet`）とバイト一致。違い: Pythonの `ControlGainPacket` は、真偽値以外の「真になる値」も受けるが、C++は真偽値だけ。

### 残り（2b〜2d）

- 2b 搬送: 状態の受信（TCPサーバー、`ipc_framing`）と、制御の送信。Pythonのサービスとの往復で確かめる。
- 2c プロセス: 起動（環境・優先度・ジョブ・ログ）、死活、停止の順序。実機で確かめる。
- 2d 仕様の組み立て: サービスの起動引数と環境変数。Pythonの `build_process_specs`（`dry_run_lines`）と比べる。計画作成はPythonの子プロセスを起動する。

### 2b 搬送（実装済み）

`native_ui/controller/transport.hpp/.cpp`（Winsock）と、試験用の `controller_transport`。

- `MessageReceiver`（`UdsSeqpacketReceiver`）: 排他的に待ち受け（`SO_EXCLUSIVEADDRUSE`、使用中のポートはエラー）、サービスの接続を複数受け、
  各接続から「4バイトのビッグエンディアン長＋本体」を取り出して、`recv(timeout)` で返す。上限（64 MiB）を超える長さの接続は切る。
- `PushServer`（`UdsSeqpacketServer`）: 接続は1つ（RFバックエンド）。`send` は、つなぎがなければ偽、送れなかった分は次の `send` で送る
  （Pythonと同じ）、未送信が8 MiBを超えたらその接続を切って偽。`TCP_NODELAY`。
- `app/tests/test_controller_transport.py`（4件）: PythonのクライアントからC++の受信へ（3接続、空・小・7万・30万バイト、分割書き込み、
  上限超えの長さで切られる接続）、C++の送信からPythonのクライアントへ（3 MiBまで、接続前は偽）、読まない相手が切られること、ポートの使用中。
  すべてPythonの `_tcp.py` と同じ結果。

注意（テストで見つけた）: 送信側が残りを送るのは次の `send` のときだけ。制御メッセージは間隔が空くので、大きなメッセージを送ると、
残りは次の制御まで届かない。制御メッセージは数十バイトなので、実際には起きない（Pythonも同じ作り）。

### 2c プロセスの管理（実装済み）

`native_ui/controller/process.hpp/.cpp` と試験用の `controller_process`。

- `list2cmdline`: CPythonの `subprocess.list2cmdline` と同じ引用符の規則（空文字、空白・タブ、引用符、行末のバックスラッシュ）。
- `Child::spawn`: `_spawn_process` と同じ起動 — 環境は「自分の環境＋`PYTHONUNBUFFERED=1`＋仕様の環境」（名前は大文字小文字を区別しない）、
  作業フォルダ、出力は一時ログ（`std-t98-<名前>-<8文字>.log`、閉じると消える、子へ継承）、標準入力はNUL、`CREATE_NO_WINDOW`、
  優先度（HIGH／ABOVE_NORMAL）、親が終わると子も終わるジョブオブジェクト（kill-on-close、1つのジョブに全員）。
- `poll`／`terminate`（`TerminateProcess(…, 1)`、Popenと同じ）／`kill`／`wait`／`log_tail`（`_tail_log`：空でない最後のN行）。
- `terminate_all`: `_terminate_processes` と同じ順序（全員を終了 → 各5秒待つ → まだなら再度終了し5秒、だめなら強制）。
- `write_pid_file`: `std-t98-pids.json`（`json.dumps` と同じ書式）。
- `app/tests/test_controller_process.py`（8件）: 引数の組み立て300通りと手作りの引数（空白、引用符、日本語、行末の `\`）が `list2cmdline` と一致。
  同じ子プロセス（Pythonの試験用スクリプト）を、Pythonの `_spawn_process` とC++で起動して、子が見る argv・作業フォルダ・環境変数・
  優先度クラス・ジョブ所属・標準入力、出力のバイト列が一致（3つの役割）。ログの末尾、終了コード、`terminate_all`（3つの子が1で終わる）、
  コントローラーが強制終了されると子も消えること。

違い: Pythonの `_tail_log` は、文字コードで読めないログだと空文字を返すが、C++はバイトのまま返す（失敗の説明が出る方が良い）。

残り: 2d（サービスの起動引数と環境変数の組み立て、インタープリターの探索、計画作成の流れ `DeferredBackend`、死活（`STALLED`）、停止の順序）と、
それらを束ねる `Supervisor`。実機での起動・停止の確認は、束ねた後に行う。


### 2d-1 起動の仕様の組み立て（実装済み）

`native_ui/controller/stack_specs.hpp/.cpp`（`resolve_stack`、`apply_start`、`json_dumps_strings`、`native_protocol_program`、`rf_program_path`）と、
試験用の `controller_specs`。`StackSupervisor.__init__ / resolve() / start()` の「何を、どの引数・環境で起動するか」の部分。

- 受信モードの検査（local／client／server、services_onlyとの組み合わせ）、Pythonの探索（上書き → 環境変数 → 候補、各候補でimportの確認を実行）、
  秘話サービスの有無（モデルファイルの有無）、状態・制御ソケット（環境変数 `STD_T98_MULTI_*_SOCKET` か既定）、IPやサーバーのときの6つの空きポートと環境変数、
  プロトコルサービス（`protocol_service.exe` をマニフェストのSHA-256で確かめ、なければPython版）、バックエンドの引数（制御ソケット）。
- 開始時の編集: 音声サービスへ `--stop-file`、`--rf-args-json`（`json.dumps` と同じ書式：区切りは「, 」、非ASCIIは `\uXXXX`、DELも）、
  DQPSK時のバックエンドへ `--rf-stop-file`。
- `app/tests/test_controller_specs.py`（14件）: 11通りの受信モード・引数（通常、サービスのみ、秘話なし、プロファイル付き、DQPSK、日本語・引用符・DEL・絵文字を含む引数、
  クライアント、サーバー、短すぎるトークン、不正なモード、矛盾する指定）で、Pythonの監督が作る仕様と、プロセス・プログラム・引数・環境が一致。
  環境変数によるソケットの上書き、プロトコルのマニフェスト（環境変数 `STD_T98_PROTOCOL_NATIVE=0` でPython版）、引数のJSON書式も一致。

違い: Python探索の「実行中のPython（`sys.executable`）」の候補は、C++にはない（同梱のPythonが次の候補）。

### 残り（2d-2）

仕様ができたので、それを使う実行部分: 状態サーバー・制御サーバーを開く、プロセスを起動する（`rf_backend.exe` は、まずPythonの計画作成を走らせて、
成功なら計画を渡す `DeferredBackend` の流れ）、死活（子の終了、`STALLED`）、停止の順序（音声が自分で閉じるのを待つ）、
`set_*`（制御メッセージの送信）、帯域の切り替え。これらを束ねる `Supervisor` を作り、実機で起動・停止して確かめる。


## 12. 段階3: 最小のコントローラー（調査と分解）

目標: `controller_native.exe`。画面から切り替えて使える（`--controller native`、既定はPython）。受信の開始・停止、帯域、ゲイン・AGC、スケルチ、音量、
状態と表示フレームの配信ができる。移していない要求は、エラーを返す（共存の方法Aでは、後でPythonの追随役へ渡す）。

### 調べて分かったこと

- **画面は寛容**: 状態JSONを、`contains` / `value(キー, 既定値)` で読む。キーが無くても落ちない。実機の状態は43キー（63 KB）。
  大きいのは、`audio`（13.6 KB）、`audio_schema`（10 KB）、`profile_tools`（11 KB）、`iq_capture`（5 KB）、`rf`、`tuner`、`gain_compare`。
- **受信開始の引数づくり（`Controller._start`、約60行）が中心**。入力は次のとおり。
  - プロファイル（TOML）と帯域のキー → `--config`、`--band`（`_config_args`）
  - ゲイン・スケルチ・自動ゲイン・ハードウェアAGC、HackRFのゲイン、通話チャンネル（`_call_channels`: 役割の設定と帯域から）
  - 弱い局向け・両方式、追加引数、IQ補正、データ受信（DQPSK）の設定、帯域ごとの受信方式（`--no-fsk`）、RF接続（`rf_settings`：完了）
  - 音声サービスの引数（`audio.configure_backend`、`audio.service_args`：`audio_settings.json`）
  - SDRを使っている別のプロセスの確認（`find_holders`）
- Pythonの `Controller` は、監督を作る関数（`factory`）を差し替えられる。**引数づくりの突き合わせは、`factory` で受け取った `backend_args` / `audio_args` を比べればできる**。

### 分解（各項目で、Pythonと突き合わせる）

| | 内容 | 突き合わせの方法 |
|---|---|---|
| 3a | 静的な定義: 帯域（`channel_plan`）、役割のメニュー、音声設定のスキーマ、オプションの範囲 | Pythonから書き出したJSONを、C++が読む。書き出しの元と一致を確認 |
| 3b | 設定: `settings.json`（`settings_store`はC済み）、プロファイル（TOMLの読み取り）、帯域ごとの受信方式（`reception_plan`） | 乱数の設定で、読み取り結果が一致 |
| 3c | 受信開始の引数づくり（`_start`、`_config_args`、`_call_channels`、`_demod_args`、`_extra_args`） | 多数の設定で、`factory` が受け取る `backend_args` と一致 |
| 3d | 音声設定ファイルと音声サービスの引数（`AudioSettingsFile`） | 設定ファイルの組み合わせで `audio_args` が一致 |
| 3e | 状態JSONの組み立て（43キー）。静的な部分は3aのJSON、動的な部分は監督・設定から | 同じ入力で、Pythonの状態JSONと一致（キーの順序以外） |
| 3f | 画面との接続（トークン、要求の受付、状態・フレームの配信）、所有者ループ、要求: start / stop / gain / squelch / band / profile / volume / voice_output など | 画面の要求の記録を再生して、状態の流れを比べる。実機 |
| 3g | 起動の組み込み（`--controller native`）、実機での通しの確認 | Pythonコントローラーと並べて動かす |

規模の見立て: 3a〜3eが、Pythonの約1,500行分（コントローラーの設定・引数・状態の部分と、`audio_settings`、`reception_plan` の読み取り）。
3f〜3gが、接続・ループ・要求の受付と、実機の確認。

### 3b-1 TOMLの読み取り（実装済み）

`native_ui/controller/toml.hpp/.cpp`（`parse_toml`）と試験用の `controller_toml`。プロファイルとプリセットが使う範囲のTOML（コメント、テーブルと
ドット区切りの名前、裸のキーと引用符つきのキー、基本・リテラル・複数行の文字列、整数（`_`、0x/0o/0b）、浮動小数（inf、nan、指数）、真偽値、配列、
インラインテーブル）を、JSONとして読む。tomllibが拒否する入力（重複キー、テーブルの二重定義、ドットキーで作ったテーブルの再定義、インラインテーブルの拡張、
先頭の0、BOM、不正なエスケープ）は、エラーにする。日時と、テーブルの配列（`[[x]]`）は読まない（エラー）。
`app/tests/test_controller_toml.py`（58件）: リポジトリのプロファイルとプリセット、手書きの境界（上のエラーと、改行コードなど）、乱数600通りが、tomllibと一致
（整数と浮動小数の区別、inf・nanを含む）。違い: int64を超える整数は、Pythonは読み、C++はエラー（プロファイルには出ない）。

### 3a/3b-2 帯域と設定（実装済み）

`native_ui/controller/bands.hpp/.cpp`: 内蔵の帯域表（`app/tools/export_bands.py` が `channel_plan.BUILTIN_BANDS` から `band_table.inc` を生成し、C++に取り込む。
古くなるとテストが落ちる）、ユーザー帯域（`custom_bands.json`、`CustomBandSpec.validate` と同じ検査）、`band_for_raster`、`BackendConfig`（`config_from_toml`:
未知のキー・節の拒否、`auto_gain_call_freqs` の整形、HackRFのゲイン段の検査）、`apply_band`、`resolved_*`。試験用に `controller_config`
（`Controller._configure` の、プロファイルと帯域に依存する部分: 設定、チャンネル表、ゲイン、自動ゲイン、AGC、スケルチ、HackRFのゲイン）。
`app/tests/test_controller_bands.py`: 全帯域 × プロファイルなし／実プロファイル、乱数150個のプロファイル × 帯域、未知のキー、ユーザー帯域（検査に落ちる11種を含む）が、Pythonと一致。
未対応: `[reception]` の検査（`reception_plan.parse`。誤記を開始時に出す部分）は、次の段階。設定の値の型は、Pythonと同様に検査しない（HackRFを除く）。

### 3b-3 受信方式（実装済み）

`native_ui/controller/reception_plan.hpp/.cpp`: プロファイルの `[reception]` の検査（`parse`）と、帯域・周波数ごとの解決（`resolve`: コーデック、変調、
4値FSK／DQPSK／IQの入り切り、各値の出どころ）。`config_from_toml` が検査を呼ぶので、誤記は開始時にエラーになる（Pythonの `load_config_file` と同じ）。
`app/tests/test_controller_reception.py`: 全内蔵帯域 × 周波数（T99の周波数を含む）で、実プロファイルと乱数120個の表（不正な値・綴りを含む）が、Pythonと一致。

### 3c 受信開始の引数づくり（実装済み）

`native_ui/controller/start_args.hpp/.cpp`（`build_backend_args`）: `Controller._start` のローカル受信の部分。`--config` / `--band`、ゲイン・スケルチ・AGC、
HackRFのゲイン段、ソフト自動ゲインの詳細（通話中は上げない、上限、通話チャンネルの除外／ソロ）、`--c-chanbank --c-frontend`、弱い局向け・両方式、
データ受信（DQPSK: 帯域の切り替えの反映、固定周波数の検査と、IQ受信範囲の検査）、`--no-fsk`、追加引数（`shlex.split`）、IQ補正。Pythonの `str(float)` と同じ
文字列（`python_float_repr`）を使う。入力は、設定の値（`Preferences.get` が返す形）、プロファイル、帯域、ゲイン状態、役割（周波数の一覧）。
Pythonの `_start` に残る、RFクライアント／サーバ（`unsupported`）と、追加引数が周波数の幾何（`--sample-rate` `--freq` `--pfb-channels` `--band` `--config`）を
上書きする場合は、`unsupported` を返す: 段階3の統合では、Python追随役に開始を任せる。
`app/tests/test_controller_start_args.py`: 実コントローラー（`factory` で起動引数を捕まえる）と、乱数250件（プロファイル、帯域、設定値、役割、HackRF）で一致。
`str(float)` の乱数300件、`shlex.split` の乱数400件も一致。

### 3d 音声設定ファイル（実装済み）

`native_ui/controller/audio_settings.hpp/.cpp`（`AudioSettingsFile`）: `audio_settings.json`（音声サービスが0.5秒ごとに読み直す同じファイル）の読み書き。
自分の管理外のキーは、順序ごと保つ（`ordered_json`）。音量（0〜200%）、声の出力、役割（除外・聞かない・ソロ・優先・通知。矛盾する役割の解除、
`excluded_frequencies` と同じ正規化）、`configure_backend`（受信ラスタの周波数と、帯域・プロファイルから解決した `channel_codecs`）、データフォルダの解決
（`data_paths`: `~`、ドライブ、相対、`..`、旧既定パスの移行）、音声サービスの引数（`--audio-settings`、`--record-dir`）。書き込みは一時ファイル → 置換（20 ms × 25回の再試行）。
`app/tests/test_controller_audio_settings.py`: データフォルダ14通り、既定のパス、乱数160件の操作列（初期ファイルは、なし・壊れたJSON・配列・型違いの音量・日本語やネストを含む）で、
ファイルの内容、キーの順序、音量、役割が、Pythonと一致。
追加: `start_args` は、追加引数が周波数の幾何を上書きするとき、常に `unsupported` を返す（音声の周波数表も変わるため）。
差: JSONの書き出しは、Pythonの区切り（", "）でなく詰めた形。読む側は同じ。

### 3e 状態JSON（核の部分、実装済み）

`native_ui/controller/status_core.hpp/.cpp`: 状態JSON 43キーのうち、ネイティブのコントローラーが持つ25キー — `state error mock profile band power profiles bands gain auto_gain
hardware_agc squelch driver channels has_data volume voice_output processes message roles role_menu view audio_schema spectrum_note playing_levels` — を、Pythonと同じ順序で組み立てる
（`build_core_status`）。`configure_state`（`_configure` の設定部分）、`process_chip`（処理の札）、`list_profiles`（`*.toml` の並び）、`view_preferences`、`raster_frequencies`（役割のチャンネル番号の元）。
動かない表（`role_menu`、`audio_schema` 約98 KB）は、`app/tools/export_status_static.py` が生成した `status_static.inc` を埋め込む（古くなるとテストが落ちる）。
残りの18キー（`patrol patrol_settings tuner audio notices perf usage cleanup gain_monitor profile_tools dqpsk rf eye gain_compare dqpsk_view iq_capture band_manager radio_bench`）は
段階4の機能部品: 段階3の統合（3f）では、これらを返さない（画面は `contains` で守っている）か、追随役のPythonから取り込む。
`app/tests/test_controller_status.py`: 実コントローラーの `_publish_status` と、乱数120件（プロファイル、帯域、起動前後、処理の札の状態、音声設定、設定値、Unicodeのプロファイル名）で、25キーが一致。
同時に、パスをUTF-8で扱う `u8fs.hpp` を追加（C++17の `path` は、狭い文字列をANSIとして読むため、日本語のフォルダが壊れる）。

### 3f-1 設定ファイル、3f-2 プロファイルの書き込み（実装済み）

`native_ui/controller/preferences.*`: `config/settings.json`（`Preferences`）。値は文字列で保存（真偽値は `true`/`false`、数値はPythonの `str()`）、`indent=1`・キー順・CRLFで書き、
一時ファイルから置換（再試行）。`profile_path` は、配布フォルダの中なら相対（`/` 区切り）で保存し、読むときに絶対パスに戻す。`test_controller_preferences.py`: 乱数60件の操作で、ファイルのバイトと読み出しが一致。
`native_ui/controller/profile_edit.*`: プロファイルのスカラー値の書き換え（コメントと他の行はそのまま）。行の編集は、既にCの `settings_toml.c`（`t98_toml_edit_file`）、値の文字列は `_format_scalar` の移植。
`write_squelch_threshold`、`write_gain_settings`（HackRFの段・AGC含む）。`test_controller_profile_edit.py`: 乱数150件（コメント、空、節なし、日本語、引用符）で、書いた後のファイルのバイトが一致。

### 3f-3 コントローラー本体（実装済み）

`native_ui/controller/controller_app.hpp/.cpp`（`Controller`）: Pythonの `Controller` の受信まわり。初期化（設定の読み込み、`_configure`、アイドルの表示フレーム）、
`handle(request)`（実行ループと同じ: 適用 → 成功なら `error` を空に → 状態の配信。例外は `error` に入り、開始途中なら停止）、`poll()`（監督の確認、通らなかったゲイン・スケルチの再送（Pythonの辞書と同じ順序）、
処理の札、ゲイン・スケルチ再送、停止の応答なし表示、表示フレーム）。要求: `start stop status profile band gain squelch role clear_role role_frequencies clear_all_roles view volume voice_output prevent_sleep shutdown`
（検査の文言もPythonと同じ）。受信中の帯域の切り替えは `_switch_band_live`（受信方式の署名、`live_band_switchable`、`with_band_argument`）。電源要求（スリープ抑止）はWin32の `PowerCreateRequest`。
スタックは `StackPort` の裏にあり、実体は `Supervisor`、テストでは記録する偽物。移していない要求は `Unknown action` を返す（段階4）。
未対応: SDRを使っている別のプロセスの検出（`sdr_holders`、`ControllerOptions::has_holders` で差し込む。3gの前に移す）、RFクライアント／サーバ、モック。
`app/tests/test_controller_app.py`: 乱数70本の要求列（成功・不正入力・帯域切り替えの成否・HackRF・設定なしのプロファイルなし）で、状態の25キー、スタックへの呼び出し、スタックの作成時の引数、
`settings.json`・プロファイルのバイト、`audio_settings.json` が、Pythonのコントローラーと一致。`start_args` の失敗メッセージも、Pythonの文言と一致するよう直した。

### 3f-4 画面との接続と controller_native.exe（実装済み）

`native_ui/controller/controller_server.hpp/.cpp`（`ControllerServer`）: 127.0.0.1の空きポートで待ち受け。最初のパケット（種別1のJSON `{"token"}`）を3秒以内に受け、定数時間で比較（違えば切る）。
その後、状態（種別1）と表示スナップショット（種別2）を、変わるたびに送り、種別1のJSON要求を受けて、所有者ループへ積む（上限64、パケットは最大2 MiB）。所有者ループ（`run`）は20 msごとに要求を処理し、100 msごとに `poll()`。
`native_ui/controller/controller_native_main.cpp`（`controller_native.exe`）: `--ready-file`（`.part` に書いて名前を変える）、`--parent-pid`（親のハンドルを待ち、終わったら止まる）、`--app-root`（既定は、実行ファイルの隣の `..\app`）、`--service-python`、`--fake-stack`（試験用の、何もしないスタック）。
`mock` は未対応（エラー）。`Controller` の公開パケットはミューテックスで守り、スレッド間で安全。
`app/tests/test_controller_native_exe.py`: 準備ファイル、誤ったトークンの切断、状態とスナップショットの流れ、音量・開始・ゲインの範囲外エラー・停止、窓の起動側と同じ半閉じの停止（終了コード0）、
親プロセスの終了で止まること。起動直後の表示スナップショットは、Pythonのコントローラーとバイト一致、状態の主なキーも一致。

### 3g-1 SDR保持の検出と、起動の切り替え（実装済み）

`native_ui/controller/sdr_holders.hpp/.cpp`: `core/pipeline/sdr_holders.find_holders` の移植（受信スクリプト、スタックの根、外部のSDRソフト、窓の残り。親の祖先と子孫は保護）と、Win32での生きたプロセス表
（Toolhelp。コマンドラインはプロセスのPEBから読む）。`controller_native.exe` は、`--fake-stack` でなければ、これを `has_holders` に使う。`test_controller_holders.py`: 乱数500表（PID再利用・孤児・外部ソフトを含む）で、
Pythonと同じ保持者（根、メンバーの順序、ラベル、詳細）。生きた表に、このプロセスが、親・名前・コマンドライン・開始時刻つきで出る。
起動の切り替え: `run_native_receiver.py --controller native`（または環境変数 `STD_T98_CONTROLLER=native`、既定は `python`）。`native_ui/bin/controller_native.exe` を使い、`STD_T98_CONTROLLER_EXE` で差し替え可。
`sdr_holders._NATIVE_PARTS` に `controller_native.exe` を加え、起動済みの重複の検出が、どちらのコントローラーでも効く。

### 3g-2 実機の通しの確認（C++コントローラー、2026-12-05）

`controller_native.exe` に、実際のウィンドウ（`multireceiver_native.exe --connect ...`）をつなぎ、実機のSDRで確認した。
- 起動 → 4プロセスすべてRUNNING、スペクトルとチャンネルの表示フレームが流れた（5秒で約40枚）。
- ゲイン 49、スケルチ -90 が、バックエンドに届いて、状態に反映された。
- 帯域 467 → 351 → 467: 受信方式の署名が違う（351はDQPSK）ため、Pythonと同じく、再起動の経路になった。
- 停止 → 再起動、グレースフルな停止（窓の起動側と同じ半閉じ）で、残りのプロセスなし。
見つけた点:
- 窓は、閉じた機能の窓について、毎回 `{"action": "usage_report", "open": false}` のような通知を送る。移していない操作でも `open == false` なら何もしない（エラーにしない）。
  それ以外の移していない操作は、`ネイティブコントローラーでは、まだ使えない操作です: <名前>` を返す（名前の一覧は、Pythonのソースから生成）。
- `Start-Process -WindowStyle Hidden` で起動したランチャーの子の窓は、隠れたままになる（検証の起動方法の問題で、本体の不具合ではない）。

## 13. 段階4: 追随役のPython（4a-1 実装済み）

方針（2026-12-05に決定）: C++コントローラーが、受信スタックと、窓との接続を持ち、まだ移していない機能（18キー）は、Pythonのコントローラーを「追随役」として裏で動かして任せる。

- `native_ui/controller/follower_link.hpp/.cpp`（`FollowerLink`）: `app/tools/native_controller.py` を、配布のPythonで起動（親プロセス監視つき、`python\Library\bin` を `PATH` の先頭に）、窓と同じ作法（トークン、状態パケット）でつなぐ。
  接続前の要求は、待たせて、つながってから送る。停止時は `shutdown` を送り、使用状況の保存を待ってから終了。
- `Controller` への組み込み: 開始・停止・`shutdown` 以外の全要求を、追随役に中継する（設定と選択を、同じに保つため）。C++が持たない要求は、追随役に任せ、その答え（`serial_ack` で対応を取る）の `error` を、そのまま状態に出す。
  追随役の状態から、18キー（`patrol patrol_settings tuner audio notices perf usage cleanup gain_monitor profile_tools dqpsk rf eye gain_compare dqpsk_view iq_capture band_manager radio_bench`）を取り込む。
- Python側の変更: `Controller` が、要求の `serial` を覚えて、状態に `serial_ack` として載せる（窓は、知らないキーを無視する）。
- `controller_native.exe`: 既定で追随役を起動（`--no-follower` で止める。`--fake-stack` では、`--follower` を付けたときだけ）。
- 試験: `test_controller_native_exe.py` に、本物の追随役でつなぐ試験を追加（音声オプションの変更が状態に反映される、不正な値は追随役のエラーが出る、閉じた窓の通知はエラーにしない）。

今の限界（4a-2、4a-3で解消）: 追随役は「停止中」のまま。受信中の状態に頼る機能（使用状況、処理状況、通知、巡回、アイパターン、IQ記録、ゲイン比較、ゲインの動き）は、まだ動かない。
追随役に、受信の状態パケットを渡す（4a-2）、追随役が出す制御（帯域の切り替え、IQ記録、アイのチャンネル）を、C++側が実行する（4a-3）、開始・停止を追随役に知らせる。

### 4a-2 追随役への受信の状態の受け渡し（実装済み）

追随役のPythonが、受信中の状態を読む機能（使用状況、処理状況、通知、巡回、アイパターン、IQ記録、ゲイン比較・ゲインの動き、再生レベル）を、そのまま動かせるようにした。
- C++ → 追随役: 開始と停止を知らせる（追随役は、同じ引数で開始する）、サービスの状態パケット（種別4、生のバイト。溜まったら古いものから捨てる。要求は捨てない）、処理の札（種別5）。
  `Supervisor::set_packet_sink` が、パケットを畳み込む前に、生のバイトを渡す。
- 追随役 → C++（種別6の呼び出し）: 帯域の切り替え（巡回）、ゲインの自動調整の詳細、周波数の自動補正、IQ補正、アイのチャンネル、IQ記録。C++が `Supervisor` で実行する。
  帯域の切り替えは、C++の `band` 要求として適用し、追随役には、返さない（追随役は、もう知っている）。
- 追随役 → 窓: アイパターンのパケット（種別3）を、C++が窓の接続へ中継する。
- Python側: `core/ui/follower_stack.py`（`RemoteSupervisor`: `StackSupervisor` と同じ形で、受け取ったパケットから `StatusAggregator` を作る）、`native_controller.py --follower`、
  `ControllerServer` が、種別4・5を受け、種別6を送る。
- 試験: `test_follower_stack.py`（記録した実際のパケット1,500個で、`StatusAggregator` と同じになる）、`test_controller_app.py` の追随役の経路（要求の中継の順序、開始・停止、未対応の要求の答え、帯域の呼び出し、状態のマージ）。
- 実機: 受信中に、追随役が「running」になり、使用状況の件数が増え（UNREGISTERED 1594→1598）、ゲインの動きの点が流れた。
限界: 追随役の制御の成否（IQ記録が始まったか等）は、追随役に返らない（楽観的に成功とみなす）。追随役が、フレームを自分でも作る（Pythonの負荷が残る。移行で減る）。

### 4b 実際の窓での確認と、配布への組み込み（2026-12-05）

C++コントローラー + 追随役 + 実際の窓で、実機のSDRを受信しながら確認した。
- IQ記録: 要求 → 追随役が決める → C++が `capture_iq` を実行 → バックエンドが記録 → 追随役の状態に「記録しました（30秒・192 MB）」が出た。
- アイパターン: 窓が開く要求 → 追随役 → C++がバックエンドへ → アイのパケット（種別3）が、C++から窓へ届いた。
- 巡回: 467 ↔ 468 を10秒ごとに、受信を止めずに切り替えた（追随役の巡回 → C++が帯域の切り替えとして適用）。巡回の設定は元に戻した。
配布: `native_ui/bin/controller_native.exe` を、配布の一覧（`publish_distribution.py`）に加え、`DCR_Receiver_cpp_controller.bat`（`STD_T98_CONTROLLER=native` で、通常の起動を呼ぶ）を追加。
通常の `DCR_Receiver.bat` は、これまでどおり、Pythonのコントローラー。
