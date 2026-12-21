# Cスレッドのデバイス出力ループ

`src/output_loop.c` の専用Cスレッドが、PCM到着待ち、PortAudio open/start/write/close、オープン失敗の再試行、連続アンダーフロー復旧を実行する。CRTのスレッド初期化・終了を伴う `_beginthreadex` を使用する。Python関数ポインターやPythonコールバックをCへ渡さない。sounddeviceと同じ初期化済みPortAudio DLLを借りる。

`core/audio/native_output_loop.py` は準備済みFIFOからPCMを供給し、Cのイベント通知を受けて既存のカウンター・再生表示・ログへ反映する。Cは一件のPCMと一件の通知だけを保持し、ACK方式で通知を上書きしない。PCMはCキューの独立leaseを保持して直接渡す。DONEまたはCスレッド終了まで解放しない。通知処理の例外ではACK前にstopを発行し、C終了を待ってからleaseを解放する。

停止・スピーカー変更はC eventで通知。再接続待機は中断可能で、変更後のデバイスに同じPCMを渡す。オープン完了後の変更も書込前に再確認する。PortAudio呼出しが実行中の場合はその完了まで待ち、PCMの先行解放や別スレッドからの強制破棄をしない。

PortAudioのデバイスID/default/latency/host設定の解決はsounddevice側に残す。起動時にnative非対応・初期デバイス照会失敗・host固有設定・カスタム出力・巨大な公開カウンターがある場合は、既存Python実行ループへ戻す。PCMをCへ渡した後に失敗しても同じPCMを再実行しない。実行中にC非対応のSDK設定へ変更された場合は安全終了し、既存互換経路への切替をエラーとして通知する。通常のUIスピーカー変更には対応する。

2026-12-03検証: テスト用PortAudioのthread IDを記録し、open/write/closeがPython供給スレッドと異なる同じCスレッドで実行されることを確認。オープン一回失敗後の復旧、書込失敗後の次PCM、連続アンダーフロー、空キューでの停止、10秒再試行待機の中断、スピーカー変更と開いた直後の変更、書込中のqueue clear、通知例外時のACK/stop順序とlease寿命を確認。PCM hash、frames、カウンター、再生表示も確認。同梱Pythonでも通常終了。関連pytest278件成功・1件スキップ、CTest8件成功。実デバイスは開かない。

同梱Pythonで事前投入した80ms PCMを100件、テスト用PortAudioへ排出する比較（起動/終了含む）は、従来のPython制御+C writerが3.220ms、Cデバイスループが5.754msの中央値。8試行を交互順で測り、C版は1件あたり約0.058ms。通知とスレッド間ハンドオフに追加負荷がある。実時間のデバイス待ちを含まず、キュー深度も測定用の100件であり、本番の待機列上限3とは別。実機遅延や品質・総負荷は未測定。結果は `D:/ai/ambe_ai/tmp/native_device_loop_20261203_v1/benchmark.json`。

UI変更・受信停止なし。新しいハッシュ名DLLを配置し、次回プロセス起動時に適用する。デバイス実行ループはCへ移ったが、準備/推論の実行、PCM供給、SDK設定解決、状態通知の反映、逐次spoolにはPythonが残る。次は逐次spoolと録音管理を進め、残る接続処理はIPC/サービス統合と併せて移す。
