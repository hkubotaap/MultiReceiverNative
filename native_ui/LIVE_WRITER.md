# ライブPortAudio書込のC移行

`src/live_writer.c` にブロッキング出力のopen/start/write/closeを実装し、 `core/audio/live_writer.py` から既存の `_open_audio_stream` へ接続した。48kHz・mono・int16、ブロック長、clip/dither等のflags、device、latencyを維持する。

使用するPortAudio DLLはsounddevice._libnameと同じ。sounddeviceが初期化済みのDLLを借りてLoadLibraryの参照だけを保持し、この経路ではPa_Initialize/Pa_Terminateや別のデバイス列挙を行わない。パラメーターの解決は同梱sounddeviceの `_get_stream_parameters` を使い、既定デバイス/文字列デバイス/low/high latencyの意味を保持する。host固有設定、カスタムRawOutputStream、旧DLL、C接続作成不可の場合は既存sounddevice経路を使う。実際のPaOpenStream/PaStartStreamエラーは握り潰さず、従来のPortAudioErrorと再試行へ返す。

Pa_WriteStreamの出力アンダーフロー-9980はTrueとして扱い、他のエラーはsounddevice._checkで同じ例外へ変換。既存の書込ループは正常書込後だけplayed_untilとwrite countersを更新する。失敗時の破棄・待機・再オープン、連続アンダーフロー閾値、スピーカー変更時のclose/openを維持する。これらの再試行/判定ループそのものとcondition・スレッド実行はPythonに残り、出力全体がCへ移ったとは扱わない。

テスト専用の `test_portaudio.dll` をbuildディレクトリだけに作成し、実機を開かずにC→PortAudio ABIを検証する。このDLLはapp配布先に配置しない。PCMのFNV hash・frames、device、format、channels、rate、latency、blocksize、flags、NULL callback/input/extraを確認。open失敗、start失敗の解放、正常書込、アンダーフロー、書込失敗、close/destroy/GC、再試行、スピーカー切替、失敗した書込で再生表示を出さないことを確認。実際の準備/書込スレッドでもnative writerを通して出力と停止を確認。同梱Pythonでも単体検証を通常終了した。実物の出力デバイスはこの検証では開いていない。

2026-12-03: 関連pytest267件成功・1件スキップ、CTest7件成功。録音用C出力の既存callback/seek/gainテストも成功。実機音声品質・デバイス遅延・速度比較は今回未測定。UI変更・受信停止なし。library_audio_5d9aa484f845ec30.dll を配置し、次回プロセス起動時に適用する。

残る出力工程は再試行を含む実行ループ、CキューからC writerへの直接受け渡し、逐次spool。続いて録音管理、IPC/サービス管理を移す。
