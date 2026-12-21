# 録音付帯情報の解析

既存録音画面から使う内部部品。UIやコーデック選択は変更しない。

| ファイル | 担当 |
| --- | --- |
| `src/recording_metadata_reader.cpp` | RAWヘッダ検査、EDU解析、品質スナップショット、表示用集計 |
| `src/recording_metadata_reader.hpp` | C++内部インターフェースと集計結果 |
| `src/recording_metadata_api.h` | Pythonから呼ぶ固定C ABI 1の宣言・単位・所有権 |
| `src/recording_metadata.cpp` | ABI引数検査と例外のエラー変換 |
| `../app/core/audio/recording_metadata.py` | DLL検証・ロード、ctypes宣言、Python用の結果変換 |
| `../app/core/audio/native_recording.py` | 一時ファイルの所有、C復号プロセスとの接続 |

JSONは1行ずつ読み、必要な44バイトのレコードに変換してから解放する。保持するのはRAWのバースト数までのレコードだけ。対応するEDUの行数が一致しなければ、全バーストに既定の品質を使う。対応不一致時に、採用しない行の品質値だけを理由として失敗させない。効果表示はEDU全体、バッファ長は対応が取れた行から集計する。

ABIのパスはUTF-16、個数・フラグは32ビット、バッファ上限は64ビットの80 ms単位。出力ファイルとエラーバッファは呼出し側が所有する。返値0が成功、-1が失敗。例外はDLLを越えない。失敗時の途中ファイルを採用しない。通常の録音切替では処理結果を破棄し、一時ファイルを解放する。各呼出しは独立し、可変の共有状態を持たない。

`app/tools/build_native_ui.py --stage` はテスト成功後、ハッシュ名のDLLとmanifestを配置する。ロード済みDLLを上書きしない。ABIを変更する場合は、ヘッダ・ABI番号・Python宣言・ビルドmanifestを同時に更新する。

速度比較は `app/tools/benchmark_recording_metadata.py RAW EDU --output-dir 新しいtmpフォルダー --baseline-name 旧DLL名` で再現できる。Python・旧DLL・現DLLの実行順を入れ替え、ウォームアップ後の中央値、各試行、DLLハッシュ、出力一致を保存する。測るのはEDU読込・スナップショット・表示用集計で、音声合成や再生開始時間は含まない。

回帰確認は `app/tests/test_native_recording.py`。PCM一致に加え、EDU欠損・行数不一致・不正値・取消・日本語パス・同時実行・ABIエラーバッファを検証する。
