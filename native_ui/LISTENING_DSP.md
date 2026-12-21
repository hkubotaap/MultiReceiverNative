# 録音試聴の音量追従・聞き取り調整

既存の録音画面とライブ出力から使うC DSP。設定項目・処理順・音声サンプル数を維持し、保存済みの音声や復号器状態を変更しない。ライブ受信サービスの `AudioOutputWorker` も `ListenEnhancer(native=True)` を使う。ライブの出力待ち・アイドル時リセット・AI雑音除去との処理順は既存のまま。

| ファイル | 担当 |
| --- | --- |
| `src/listening_dsp.h` | ABI 1、配列レイアウト、バッファの所有権 |
| `src/listening_dsp.c` | 音量追従、1024点FFT、雑音推定、129タップFIR、IIR、圧縮、ゲイン、リミッター |
| `../app/core/audio/listening_dsp.py` | ハッシュ検証、ctypes接続、既存オブジェクトとの状態交換 |
| `../app/core/audio/listening_agc.py` | 入力検査、C音量追従の呼出し、比較用の従来実装 |
| `../app/core/audio/listening_enhance.py` | 設定の検査・係数生成・再構築とリセット、Cチェーンの呼出し |
| `../app/key_tool.py` | 既存画面から `ListenEnhancer(native=True)` を使う |

処理順は音量追従、雑音除去、低域・高域カット、明瞭さ、圧縮、固定ゲイン、リミッター。雑音除去の遅延は既存の64サンプルを保つ。雑音床・パワー・周波数ゲインは、リセットしても保持し、履歴とFIR末尾だけを消す。設定変更時の再構築は既存Pythonクラスが担当する。音量追従は20 msごとに状態を進め、端数チャンクも従来どおり扱う。

Cは可変の共有状態やヒープ確保を持たない。状態・PCM・FFTの不変テーブルは呼出し側が所有し、同じストリームの呼出しは直列にする。FFTの作業領域は呼出し中のスタック上。8/48 kHzを回帰検証し、最近傍偶数丸めと非FMAの演算順を維持する。原PCMから毎回処理を作り直すため、再生し直してもAGCやフィルターを重ねない。

ライブの `SpeechAgc` もCを呼ぶ。録音用 `ListeningAgc` とは別のアルゴリズムを保ち、8 kHzの各サンプルで50 msの包絡、20 msアタック、設定されたリリースを進める。補間・誤りの多い区間ではholdにより包絡・ゲイン・初期高速追従カウンターを固定する。新しい区間は包絡と初期カウンターをリセットし、チャンネルのゲインは引き継ぐ。`SpeechAgc(native=False)` は比較用。

`ListeningAgc(native=False)`、`ListenEnhancer(native=False)` は比較用。従来経路も残し、追加DLLのない旧配布物ではそちらを使う。整合性不良のDLLは明示的にエラーにする。使用中のDLLを上書きしないよう、ビルドツールがハッシュ名とmanifestで配置する。

固定音量モードの全体・逐次RMS統計とCRC加工は、別部品の `library_postprocess` へ移した。接続と仕様は [LIBRARY_POSTPROCESS.md](LIBRARY_POSTPROCESS.md) を参照。設定処理、画面向けデータ変換、スペクトログラム、画面にはPythonが残る。

欠落・取りこぼし判定、品質ゲインとレート変換にもCカーネルを追加した。境界と残る制御は [PACKET_DSP.md](PACKET_DSP.md) を参照。通常試聴のRAW/EDU解析は `recording_io` へ移行済みで、画面用データ変換や制御はPythonに残る。

回帰は `app/tests/test_listening_dsp_native.py`。8/48 kHz、極端な設定、無音・再開、端数、再構築・リセット、偶数丸め、通常/受信相当の逐次再生、原音からの再試聴、DLL欠損を確認する。

`app/tools/benchmark_listening_dsp.py --output-dir 新しいtmpフォルダー` は10秒の合成音声を使い、従来・新版を交互に処理する。音量追従単体、聞き取り調整、雑音除去、全体を8/48 kHzで測り、サンプル差・各試行・中央値・DLLハッシュを保存する。ファイル読込・復号・UI・デバイス出力は含まない。
