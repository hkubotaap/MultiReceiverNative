# RAW・EDU・WAV録音書込とWAV確定

`src/recording_writer.c` と `core/audio/recording_writer.py` をCallRecordingへ接続した。排他的なファイル作成は既存のPython xb/xを維持し、作成直後に所有パスを登録してからCへハンドルを複製する。Cが追記・seek・書込を担当し、閉じるときはC複製を先に閉じて元のファイルを閉じる。UTF-8 EDUは既存のTextIOと同じCRLFへ変換する。JSONデータの組立て・シリアライズはPythonのまま。

WAVは8kHz・mono・PCM16のRIFF/fmt/dataヘッダーをCで作成し、各writeframes後にサイズを更新する。終話時に再度サイズを確定し、無音声の空録音も44-byte WAVにする。RIFF上限を超える入力は書込前にエラーにする。録音中のヘッダーが読めることと、従来のwaveモジュールとバイト単位で一致することを確認する。OSキャッシュまでの通常WriteFileであり、従来flush同様、電源断に対するfsync保証は追加しない。

一つの録音のRAW→EDU→WAVという書込順は維持する。複数ファイルを一括トランザクションにする変更ではない。未対応DLLや複製不可では元のPython IO/waveを使う。C書込に入った後のエラーは参照処理へ再試行しない。短時間/低CRCの保存可否、pendingフォルダーからの公開、共有違反の再試行、作成ファイルだけの削除、同期集計、録音ワーカーはまだPythonで、既存動作を維持する。

2026-12-03検証: ネイティブ/従来のCallRecordingへ同じ180パケットと可変長PCMを入力し、各書込のRAW・日本語/改行を含むEDU・WAVをバイト単位で比較。録音中WAVのパラメーター/フレーム数、空録音、時間/CRCによる除外、pending公開、失敗時の後片付け、read-only IO、旧DLLを検証。RALCWIの録音・終話処理、フレーム記録設定、品質、鍵復元の既存テストも成功。同梱Pythonで比較が通常終了。関連pytest104件成功、CTest10件成功。C単体でもseek/上書き/追記、WAVヘッダー・空WAV・RIFF上限での非変更を確認。

同梱Pythonで600回のRAW/EDU/WAV書込+close、ゼロPCM80ms/packet・固定メタデータを比較。中央値は従来35.217ms、C版37.582ms（差は1件あたり約0.004ms）。6試行を交互順で測定し、最終3ファイルは完全一致。デコード・実デバイスは含まない。結果は `D:/ai/ambe_ai/tmp/recording_writer_native_20261203_v1/benchmark.json`。

UI変更・受信停止なし。listening_dsp_8d21de0b1f99d8f0.dllを配置し、次回プロセス起動で適用。次は録音の保存可否・公開管理・索引の処理を進める。


## 2026-12-03 Grouped RAW header update and append

`listening_dsp_raw_append` now performs seek-to-start, header write, seek-to-end and payload write inside one C call. `write_raw_burst` freezes mutable buffers and keeps the existing flush call. CallRecording uses this grouped path by default for NativeFile binary writers with the new symbol. Old DLLs and ordinary file objects preserve the four-operation reference path.

Operation order and partial-failure behavior are unchanged: an error stops immediately; earlier writes may already be present, and there is no rollback or replay via another backend. Header generation, trusted-control decisions, JSON row construction, recording counters and worker/session management remain Python. The existing duplicated handle lifetime and exclusive file creation are unchanged.

Validation: 146 related pytest cases passed, bundled-runtime writer tests passed, and 13 native CTests passed. Added direct native position/content and null-input checks, actual read-only-handle rejection, closed-file rejection, old-DLL fallback and no-replay failure coverage. Existing 180-burst comparisons check RAW/UTF-8 CRLF EDU/WAV byte equality after each write, live WAV validity and publication/filtering behavior.

Bundled benchmark: 600 CallRecording.write calls including RAW/EDU/WAV, excluding construction and close. Ten alternating measured trials after two warmups: median 29.786ms reference -> 24.833ms grouped C. RAW/WAV bytes match; EDU compatibility is verified in the byte-exact regression tests. This measures writing rather than whole receiver throughput. Artifacts: `D:/ai/ambe_ai/tmp/recording_raw_append_20261203_v1`.

Staged DLL: `listening_dsp_dcaaeb5108808440.dll`. No UI edits, receiver stop/restart or physical audio tests. The staged DLL is selected on a new process start. Recording queue/worker control and index dictionary/JSON ownership still remain Python.
