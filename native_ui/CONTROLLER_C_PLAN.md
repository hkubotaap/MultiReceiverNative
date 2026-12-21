# コントローラーのC/C++化計画 — 2026-12-05

目的: Python製コントローラー（`app/core/ui/controller.py`、3,459行）と、それが呼ぶアプリ層（`app/app/*.py`）を、
C/C++にして、画面（`multireceiver_native.exe`）が直接動かす。最後にコントローラーのPythonプロセスをなくす。

## 規模（2026-12-05 計測）

- `controller.py` 3,459行。画面からの要求（アクション）88種。受付関数 `_apply` 862行。
- 呼び出すアプリ層モジュール22個、約4,500行（下表）。コントローラー側の合計は約8,000行。
- 常駐メモリ 約109 MB（Python本体、numpy、23モジュール）。CPUはほぼ0〜2%で、移行の目的は「Python不要」。
- keyツールの常駐（328 MB）は、起動時のラグを避けるため、「開くときだけ起動」にはしない（ユーザー指示）。

| まとまり | モジュール（行数） |
|---|---|
| 利用状況・許可 | usage_monitor 917, usage_rule_edit 240, usage_report 275, usage_views 158, usage_recorder 194, station_quality 225 |
| 性能・比較 | perf_monitor 661, gain_compare 384, gain_history 70 |
| プロファイル・設定 | profile_store 320, config_preview 172, rf_settings 104, dqpsk_settings 53, dqpsk_overlay 104, dqpsk_analysis 60 |
| 巡回・トリガー・通知 | iq_trigger 128, band_patrol 107, call_notifier 99, health_watch 88, iq_capture 59 |
| 整理 | data_cleanup_service 81（下に整理計画・実行のモジュールがある） |

## 進め方

1. 部品ごとにCライブラリへ移す。Pythonを基準にして、乱数系列と実データで、結果を突き合わせる（これまでの移行と同じ方法）。
2. 部品がそろったら、画面（C++）側にアクションの受付を作る。移したアクションは画面内で処理し、残りは、従来のPythonコントローラーに渡す。
3. すべてのアクションを移したら、Pythonコントローラーを外す。受信サービスの起動・停止（`stack_supervisor.py`）は、最後にC++へ移す。

順序は、依存の少ない順: 巡回・トリガー・通知 → プロファイル・設定 → 利用状況・許可 → 性能・比較 → 整理 → 起動・停止。

## 状態（2026-12-05）

完了（`protocol_core` の中のC、Pythonの基準と乱数・実データで突き合わせ済み、コントローラーが使用）:

| 部品 | C | テスト | 備考 |
|---|---|---|---|
| 対象リストの解析、巡回の判断、通話通知（IQトリガー）、受信の見張り | `watch_logic.c` | `test_watch_logic.py` | |
| RF・DQPSKの接続設定、DQPSKの活動表示 | `settings_logic.c` | `test_settings_logic.py` | |
| 許可ルール（解析・表示用文字列・照合・CSVの読み書き） | `permit_rules.c` | `test_permit_rules.py` | 照合はPythonのまま（下の注意） |
| 日ごとの通話ログ（行・時刻・読み込み） | `call_log.c` | `test_call_log.py` | 実ログ23日・437,903件が一致、読み込み 5.5→3.6 秒 |
| 受信品質タブ（集計・絞り込み・グラフ軸） | `quality_view.c` | `test_quality_view.py` | 30日表示 初回 3.99→0.38 秒、2回目以降 1.02→0.07 秒 |
| レポート（集計・要約・CSV/HTML） | `usage_report.c` | `test_usage_report.py` | CSVはバイト一致、HTMLは作成時刻以外一致 |
| 稼働率（OccupancyTracker） | `occupancy.c` | `test_occupancy.py` | 更新 15.9→4.7 µs、24時間表 7.1→0.8 ms |
| 整理（データフォルダの走査） | `data_inventory.c` | `test_data_inventory.py` | 実データ37万ファイル 8.99→0.76 秒、Pythonのメモリ 99→0.1 MB |

方針（実際にやって分かったこと）:

- 粗い境界にする。画面に出す結果（JSON、ファイル、表）まで1回の呼び出しで作る部品は、ctypesの変換が問題にならず、速くなる。
- 毎回の更新で呼ばれ、Pythonのオブジェクトを渡す関数（許可ルールの照合 `evaluate`: 2.4→40 µs）は、Cにするとかえって遅い。
  Cの版は作って、C++のコントローラー用に残している。
- 実ログを使うテストは、受信中のアプリが追記するので、フォルダのコピーを読む。

未着手（規模は2026-12-05の概算）:

| まとまり | 内容 | 規模・性質 |
|---|---|---|
| 利用状況の残り | `UsageMonitor.update`、`CallRecord`、`RadioStats`、通話の頭タブ（`sync_view`）、`usage_recorder`、`usage_rule_edit`、コントローラーの通話一覧・許可パネル・一括追加 | Pythonのオブジェクトを多くのモジュールが共有。コントローラーの該当部分（約600行）と一緒に、C++の部品として移す |
| 性能・比較 | `perf_monitor`（661行）、`gain_compare`（384行）、`gain_history` | 毎回の更新（約10回/秒）で、入れ子の辞書（スペクトルの状態、各サービスの区間の計測）を受ける状態機械の集まり。出力は判定の文章と表示項目。ctypesでの詰め替えが計算より重いので、C++のコントローラーの中で作る |
| 統計 | `RadioStats`（JSONの読み書き・集計） | 小さすぎるので、C++のコントローラーと一緒に |
| プロファイル・設定の残り | `config_preview`、`dqpsk_analysis`（読み込み）、`argparse`による追加引数の確認 | 引数の定義をC++側に作り直す必要があり、起動処理と一緒に移す |
| コントローラー本体 | `_apply`（88アクション、862行）、`_poll`、`_start`／`_stop`、`stack_supervisor.py` | 最後。上の部品がそろってから、C++で受付を作り、Pythonに渡す分を減らす |

## 次の段階: C++のコントローラーの土台（設計から）

Cの関数をPythonから呼ぶ方法は、粗い呼び出しにできる部品では効果が出たが、上の「C++のコントローラーの中で作る」部品には向かない。
次は、`multireceiver_native.exe` の中（または同じ作りの別プロセス）に、次の順でC++のコントローラーを作る。

1. サービス（RF、プロトコル、音声、秘話）の状態の受信（`ipc_status`）と、表示用データ（チャンネルの状態、スペクトル、品質）の組み立て。
2. 状態を持つ部品（性能、比較、通話の追跡、通知、巡回、稼働率）を、そのデータの上に置く（上のCの部品は、そのまま使える）。
3. 受信の起動・停止（`stack_supervisor.py` の置き換え）と、要求（88アクション）の受付。移していない分は、従来のPythonコントローラーに渡す。
4. すべて移したら、Pythonコントローラーを外す。

着手前に、設計（データの形、スレッド、Pythonコントローラーとの共存の方法）を決める。
