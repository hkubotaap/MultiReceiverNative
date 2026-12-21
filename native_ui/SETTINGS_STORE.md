# 設定と鍵の永続化（パッケージ4）— C実装

担当: Claude（ブランチ `feature/ui-logic-native`）。分担は [MIGRATION_REMAINING_PLAN.md](MIGRATION_REMAINING_PLAN.md) を参照。

## 通常の実行経路

`app/core/native/settings_store_<hash>.pyd`（`settings_store.json` が名前とSHA-256を持つ）を `core.native_settings` が読み込み、
次のモジュールは既定でCを使う。各モジュールのPythonコードは参照実装として残り、ライブラリが無い配布物
（または `T98_SETTINGS_REFERENCE=1`）で使われる。ビルドは `native_ui/CMakeLists.txt` のパッケージ4のブロックで、
配置は `native_ui/cmake/deploy_hashed.cmake`（使用中のファイルは上書きせず、ハッシュ名で並べる）。

| モジュール | Cで行う処理 | C実装 |
| --- | --- | --- |
| `core.crypto.secret_key` | 鍵の解析・書式・pack/split/検証 | `key_store.c` |
| `core.controller.Preferences`（`config/settings.json`） | 読み込み、`indent=1, sort_keys` の書き出し（CRLF）、置き換えの再試行（PermissionError のみ25回） | `settings_json.c`, `settings_store.c` |
| `core.ui.audio_settings`（`audio_settings.json`） | 読み込み、書き出し、書き込み＋置き換えの再試行（25回）、失敗時の一時ファイル削除 | 同上 |
| `core.secret.recording_keys.RecordingKeyCache` | ファイル読み込みと版の判定、記録の保持、照合、登録（一意名の一時ファイル・再確認・置き換え）、識別子（`abspath`/`relpath`/`normcase`） | `key_store_cache.c` |
| `app.profile_store` の書き込み | `[section] key = value` 行の編集（`splitlines`・`strip` の規則）、`read_text`/`write_text` 相当の読み書き | `settings_toml.c` |

Pythonに残るもの（理由）:
- プロファイルの値の読み取り（`tomllib`）: 受信バックエンドも同じ `tomllib` でプロファイルを読むため、解釈を一つに保つ。
- TOML の値の表記（`_format_scalar`）: Python の `repr`/`str` が定義そのもの。C は表記済みの文字列を受け取る。
- `Preferences` の値の文字列化とパスの相対化（`pathlib.Path.resolve`）。
- JSON の判断が分かれる入力（構文エラー、不正なUTF-8、重複キー、深い入れ子、4300桁超の整数）は `json.loads`、
  C で表せない値（独自の型・str 以外のキー・孤立サロゲート）は `json.dumps` に任せる。結果と例外は従来どおり。
- `codec_compare_settings.py`（分担外）は保存だけが `save_atomically` 経由で C になる。

## 互換性

- ファイルのバイト列は従来と同一（`json.dumps(ensure_ascii=False)`、`indent=1`/`sort_keys`、CRLF、TOML の改行）。
- 例外の型・WinError/errno・メッセージ・残る一時ファイルは従来と同一（書き込み失敗は `open()` と同じ errno 形式、
  置き換え失敗は `os.replace()` と同じ WinError 形式で2つのファイル名付き）。
- 鍵キャッシュの識別子は Python 3.12 の `ntpath` と同じ文字列で、既存の `recording_keys.json` がそのまま当たる。

意図して異なる点（極端な入力のみ。`key_tool.py` の呼び出しでは起きない）:
- 鍵キャッシュの `context` 内のタプルはJSON配列として扱う（従来は同じセッション内だけタプルとリストを区別し、再起動後は同じ扱いだった。再起動後の挙動に統一）。
- `remember` の `context`/`user_code` に組み込み型以外（int・str のサブクラス等）、int64 を超える周波数、`get` を持つ辞書以外の `context` を渡すと保存しない（False）。
- `Preferences.set` に孤立サロゲートを含む値: 従来は空の `settings.tmp` を作ってから UnicodeEncodeError、C 経路は作る前に同じ例外。

## 確認

- `app/tests/test_settings_store_native.py`: 鍵の全範囲・3万件の文字列と型、JSON の書き出し4000件×3書式と読み込み約6000件
  （正常と1バイト破損）、鍵キャッシュ1500手順の照合・登録とファイルのバイト一致（登録・照合の成功/失敗が各20件以上）、
  設定ファイルのバイト一致、TOML 編集3000件（文字列と、ファイル経由のバイト一致）。いずれも参照実装と比較。
- `app/tests/test_recording_key_cache.py`: 全テストを C と参照実装の両方で実行。
- CTest: `native_key_store`。

## 速度とメモリ（2026-12-03、実ファイルの写し、5回の最良値、µs）

| 処理 | Python | C |
| --- | ---: | ---: |
| 鍵の解析 `"10-12345"` | 1.069 | 0.084 |
| 鍵の書式 | 0.540 | 0.146 |
| `Preferences.set`（settings.json 2.6 KB） | 3745–3943 | 3443–3693 |
| `Preferences` 読み込み | 182.7 | 182.0 |
| `AudioSettingsFile.update`（3.6 KB） | 5934–6467 | 6050–6441 |
| `AudioSettingsFile.reload` | 190.9 | 192.2 |
| 鍵キャッシュを開く（343 KB） | 2960 | 1788 |
| 鍵キャッシュの照合（ヒット） | 92.9 | 72.8 |
| 鍵キャッシュの登録（343 KB のファイル） | 27890 | 8420 |
| `write_freq_err_offset`（プロファイル） | 5067–5562 | 4565–5172 |
| 鍵キャッシュ1つのメモリ（343 KB、private bytes） | 1.5 MB | 1.3 MB |

ファイルの保存はディスクの書き込みと置き換えが支配的で、差は測定のばらつきの範囲。読み込みは同等。
鍵キャッシュは C の値の表現（24バイト、int64 は直接、15バイト以下のキーは構造体内）で Python 以下のメモリになった
（初版は値64バイト・整数を文字列で持ち、開くのに 9.5 ms・3.1 MB かかったため作り直した）。
