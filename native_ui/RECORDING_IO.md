# 通常試聴のRAW・EDU読込

`recording_io` はCのみの内部DLL。既存画面の配置・操作・設定を変更せず、`post_decode.read_raw` と `key_tool.edu_frame_quality` から呼ぶ。

| ファイル | 担当 |
| --- | --- |
| `src/recording_io.h` | ABI 1、固定幅のヘッダ情報、スナップショットの所有権とエラー |
| `src/recording_raw.c` | T98RAW01/02/03の検査、周波数・識別情報・秘話状態、完全バーストの捕捉 |
| `src/recording_quality.c` | UTF-8検査、JSON字句の検証と必要な品質フィールドの抽出 |
| `../app/core/audio/recording_io.py` | DLL検証、文字列・リストへの変換、エラー型の保持と解放 |

RAWは従来どおり1個以上の9バイトブロックのレイアウトを受け付け、末尾の不完全なバーストを除外する。空の正常録音は空フレーム列。ヘッダの識別文字列は元の16バイトを返し、Python側が従来どおりUTF-8の無効部分を無視して表示用文字列にする。別コーデック・破損ヘッダ・ファイルI/Oエラーは既存の例外型へ変換する。静的CRT間でerrnoが共有されると仮定せず、エラー番号はABI出力で渡す。

openは完全バーストの不変スナップショットを所有する。借用ポインタの有効期間はcloseまで。Python側はその間に所有するbytesへコピーし、finallyでCハンドルを解放する。コピー後のファイル変更で読込済みデータは変わらない。公開 `read_raw` は既存のフレームリストを返す。通常再生の `read_raw_for_playback` は不変バッファを持つ `PackedFrames` を返し、解析時の個別参照だけで従来のリストを作る。C復号との接続は [PACKED_PLAYBACK.md](PACKED_PLAYBACK.md) を参照。

EDUは通常試聴固有の規則を保つ。F=1でheader以外の行が対象で、CRC可否とRICHの音声ブロックを返す。短いEDUは末尾を品質不明にし、余分な行・意味的に不正な行・UTF-8破損は品質情報なしとする。構文の壊れたJSON行は読み飛ばす。BOM、CR/LF/CRLF、真偽値・数値の比較、重複キー、Pythonが受け付けるNaN/Infinityやサロゲートのエスケープも互換確認した。

解析器はJSON全体を検証し、不要な診断フィールドはデコードした文字列やオブジェクトを作らずに読み飛ばす。スキーマのキーとheaderとの比較に必要なASCIIだけを保持する。行ごとのヒープ確保・JSON DOM・外部JSONライブラリを使わない。ファイル全体のUTF-8検証を一度行う。現在は2 GiB以上のEDUや深さ1000超のJSONを処理対象外とし、巨大な診断データへの無制限な確保・再帰を行わない。

`app/tests/test_recording_io_native.py` は旧RAW形式、可変ブロック数、秘話状態、端数、空・不正・別コーデック、日本語パス、スナップショット、EDUの互換を検証する。300種類の生成した特殊値・不正行・重複キーをPythonと差分比較する。

速度比較は `app/tools/benchmark_recording_io.py RAW EDU --output-dir 新しいtmpフォルダー`。旧経路と新経路を交代実行し、ヘッダ・全フレーム・品質の一致、各試行、DLLハッシュを保存する。復号・UI・デバイス出力は含めない。
