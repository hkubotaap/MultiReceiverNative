# 通常試聴の連続復号

既存の録音画面が通常試聴で使う `post_decode.IndependentCodec` のバッチ処理。UI・再生エンジン選択・CRCポリシーはここで変更しない。音声合成そのものは以前から使っているC復号器に任せ、各20 msのPython呼出し、FEC変換、秘話解除、PCMリスト構築をまとめる。

| ファイル | 担当 |
| --- | --- |
| `src/library_decode.h` | C ABI 1、借用する関数表、バッファの所有権、失敗時の扱い |
| `src/library_decode.c` | 平文の連続復号、秘話のFEC・T49変換・PN解除・連続復号 |
| `../app/core/audio/library_decode.py` | DLL検証とctypes接続、選択済みC復号器の借用、最終診断情報の保存 |
| `../app/post_decode.py` | 通常試聴との接続、診断・非対応入力での従来経路 |

復号器を新しく選び直さず、`IndependentAmbe` が選んだ既存DLLの関数とインスタンスを借りる。参照C版・位相再生成版、高域補正の状態を維持する。秘話のPNはバーストごとに同じ系列へ戻す。受信品質は受信した72ビットのハードFEC距離を使い、正常な49ビットだけに置き換えて品質を失わない。

一つの復号器を同時に複数スレッドから呼ばない。PCMは呼出し側が確保し、最終フレームの診断バッファは選択中の復号器自身のレイアウトを使う。状態・バッファ・DLLの所有権はPython側に残す。既存の入力・数値不正は従来どおり欠落イベントに変換する。バッチ全体の失敗はすでに状態が進んだ可能性があるため、同じ状態で従来経路へ再試行しない。

詳細メタデータを要求する鍵探索や、明示的にPython版を指定した場合は従来経路を使う。旧配布物にこの追加DLLがなければ従来経路へ戻る。整合性不良のDLLはエラーとして扱う。`IndependentCodec(native=False)` は回帰比較用で、利用者向けの設定は増やしていない。

通常再生では `PackedFrames` の共有バッファからCへ直接渡し、`decode_to_pcm_array` で所有するPCM16配列を受け取る。公開のフレーム/PCMリストAPIは維持する。詳細は [PACKED_PLAYBACK.md](PACKED_PLAYBACK.md) を参照。

CRC加工・固定音量は `library_postprocess`、音量追従・聞き取り調整は `listening_dsp`、RAW/EDU解析は `recording_io` へ接続した。UI向けデータ形式への変換、設定処理、画面などにはPythonが残る。非UI処理の残項目は [NON_UI_MIGRATION.md](NON_UI_MIGRATION.md) を参照。逐次再生では最初に2バースト、その後32バーストずつ渡す従来の境界を維持する。

`app/tests/test_library_decode_native.py` は、平文・標準/拡張秘話、参照/位相再生成C版、PCMと全状態、診断経路との往復、高域補正切替・リセット、不正入力、短い出力バッファ、既存画面のCRC 4モードを検証する。

速度比較は `app/tools/benchmark_library_decode.py RAW --key 2-123 --output-dir 新しいtmpフォルダー` で行う。従来・新経路を交互に実行し、先頭2バーストまでと全復号の時間、PCM一致、DLLハッシュ、各試行を保存する。比較対象はどちらも同じC合成器。RAW読込・CRC・音量処理・デバイス出力は計測に含めず、結果をクリックから実音までの遅延とは呼ばない。
