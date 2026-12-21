# 録音ディレクトリのC列挙

`src/recording_scan.c` が非再帰のFindFirstFileW/FindNextFileW列挙を行い、ファイル名・サイズ・FILETIME・ディレクトリフラグを一括バッファへ格納する。extはWindows globに任せず、大文字小文字を区別して末尾比較する。UTF-8名と固定長メタデータをPython側へ一度にコピーし、FILETIMEの100ns値をPython整数でnsへ正確に変換する。

`core/audio/recording_scan_native.py` を `recording_scan.files_in_dir` と `DirScanCache._files_in` に接続した。ディレクトリの更新時刻は従来どおり対象フォルダー自身のos.statで取得する。落ち着いたフォルダーの再利用、録音中のファイル伸長の再走査、サブフォルダーがある場合の非キャッシュ、未来時刻、derived結果の参照同一性は変更しない。名前・サイズ・mtimeの戻り値形式も維持する。

reparse point/symlink/junction/device、UTF-8へ損失なく変換できない名前、未対応入力、旧DLLはos.scandirへ戻す。NULを含むpath/extはCへ渡さず、元の検査/例外へ戻す。PathLikeを受け、bytes pathとtuple拡張子も参照経路を維持する。列挙中のOSエラーはfiles_in_dirでは取得済み結果、キャッシュ側では空結果にする既存挙動を維持する。Cは読み取り専用でファイルを作成・変更しない。

2026-12-03検証: 日本語・絵文字を含む1001ファイルでos.scandir参照と順序・サイズ・ns更新時刻が一致。空/欠損/1970時刻/大小文字拡張子/ファイル伸長/Path入力/tuple拡張子/旧DLLを確認。4スレッド24走査も一致。symlinkは作成可能な環境で参照経路へ戻ることを確認する。既存の木走査、部分edu索引、キャッシュ、絞り込み、packed playback、RAW IO、鍵キャッシュも成功。同梱Pythonで通常終了。関連pytest103件成功、CTest12件成功。

同梱Pythonで同じフォルダーの5000一致ファイルを非キャッシュ列挙し、8試行を交互順で比較。中央値は従来8.336ms、C版5.079ms。各回の順序付きメタデータは完全一致。JSON解析・索引保存・UIは含まない。測定用フォルダーは指定tmp配下で作成し、所有する範囲を確認して後片付けした。結果 `D:/ai/ambe_ai/tmp/recording_scan_native_20261203_v1/benchmark.json`。

UI変更・受信停止なし。listening_dsp_91329875d2d81c24.dllを配置、次回プロセス起動時に適用。木のたどり方、キャッシュ管理、索引の更新・JSON保存、一覧への通知はまだPython。走査全体や索引全体のC移行完了とは扱わない。


## 2026-12-03 EDU root inventory integration

`recording_index._edu_top` now uses the existing C directory snapshot for the EDU root, including flat `.jsonl` file metadata and direct subdirectory names. This removes the remaining Python root enumeration in `RecordingIndex.scan_edu`. Unsupported entries and old DLLs retain the original scandir implementation. A native enumeration error discards the incomplete root snapshot, matching the prior `list(scandir)` behavior. No recursion or file mutation was added.

Date-folder priority, wrong-date rejection, partial-day merge, the identity of untouched day inventories, fallback lookup for unscanned days and stat refresh for growing recordings are unchanged. Python still owns inventory dictionaries, merging, locks and notifications; this is an IO migration, not completion of index management.

Validation: related pytest 54 passed; bundled standalone passed; diff whitespace check passed. Tests compare root inventory against the previous scandir implementation, assert the supported native path never invokes Python scandir, and verify partial refresh, fallback and live growth. Existing native DLL is reused without rebuilding. No receiver restart or UI changes.

Bundled-runtime benchmark: 5000 flat EDU files plus two empty day folders, 10 alternating measured trials after two warmups. Full scan_edu median 11.784ms reference -> 9.312ms native, identical inventories. This excludes JSON content parsing and UI work and represents the flat layout, not a whole-library speed claim. Artifact: `D:/ai/ambe_ai/tmp/recording_edu_inventory_20261203_v1/benchmark.json`.
