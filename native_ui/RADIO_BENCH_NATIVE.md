# 無線機接続タブのネイティブ化（2026-12-17）

通常のControllerは `radio_bench_native.exe` をタブの使用中だけ起動します。
Python版 `radio_bench_service.py` は比較検証用に残しますが、通常経路では起動しません。
タブを閉じると、入力メーター・試験音・ヘルパープロセスを終了します。

## 移行した処理

- JSON-linesの要求・応答と状態イベント。
- PortAudioの初期化、機器一覧、名前とホストAPIによる機器選択。
- ReSpeakerの自動検出（WASAPI優先）、生音／処理済みチャンネル選択。
- 入力のピーク・RMS・クリップ率の測定。
- 母音「あ」の試験音生成、音量・長さの検証、再生・停止・完了通知。
- 既定出力、他APIからの同一出力、Sound Mapper等の別名への試験音の拒否。
- 入出力・チャンネル・周波数・音量の設定値の検証。保存処理は既存のAudioSettingsを利用。

PortAudio DLLの配置場所は引き続き `python/Lib/site-packages/_sounddevice_data/portaudio-binaries/` です。
ここからDLLだけをロードし、Python実行ファイル、sounddevice、NumPyは使用しません。
機器一覧の初期化は別スレッドで実行します。音声コールバックではPythonやJSONを扱いません。
Controllerからチャンネル名も渡し、画面のラベルと一致させます。

画面の説明・注意文は既存の内容を保持します。更新時は
`py -3.12 app/tools/export_radio_bench_texts.py` で `audio/radio_bench_texts.inc` を生成します。

## 検証

`app/tests/test_radio_bench_native.py` は専用のテスト用PortAudio DLLを使用し、機器を開きません。
Python版との一覧・設定・日本語文言の比較、ReSpeakerチャンネル、試験音の波形比較、
既定出力の拒否、停止、再生完了、DLL不足、ストリーム開始失敗を検証します。
Python実行ファイルのない仮の配布ツリーでも、Controllerからタブを開き、設定を保存し、
メーターを開始・停止して閉じる統合試験が通りました。
新規テスト52件が通過しました。既存の無線機ベンチ・Controller比較試験も通過しています。
接続のEOF時にも、入力・出力のストリームをabortしてcloseすることを検証します。

実PCではPortAudio DLLを使った機器一覧取得と正常終了を確認しました。
実際の入力メーター、無線機に接続した出力、試験音の実再生は未確認です。

比較用の同じ機器一覧で各5回計測した中央値:

| 項目 | Python版 | ネイティブ版 |
|---|---:|---:|
| 子プロセス起動から機器一覧表示可能まで | 333 ms | 218 ms |
| 子プロセスのピークWorking Set | 28.9 MiB | 3.9 MiB |

これはテスト用機器一覧での比較です。実PCのネイティブ版は約222 ms・13.7 MiBで、
入力28項目・出力31項目（固定項目を含む）を取得しました。子プロセスはありません。
計測値: `diagnostics/radio_native_benchmark.json`。

Controllerとヘルパーの更新は再起動後に反映します。稼働中の受信は停止しません。
