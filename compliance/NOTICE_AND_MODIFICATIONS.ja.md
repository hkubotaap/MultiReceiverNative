# 原著作物の表示と改変履歴

作成日：2026-12-22　状態：確認できた事実のみ記載。未確認の項目は「【未確認】」と明記し、確認でき次第埋めます（推測では埋めません）。

MultiReceiverNative は、次の GPL-3.0 の原著作物を利用・改変して作られています。原著作者による承認や推奨を意味するものではありません。

## 確認中の事項：AMBE+2 の復号表（TIA 規格の数値表から生成したもの）

**状態：確認中です（2026-12-22 時点で、結論は出ていません）。**

- 対象：`app/vendor/ambe2/_tables.py`、`app/vendor/c/ambe2_tables.h`（および `ambe2_baseline`、`ambe2_phase_baseline` の同等の表）。これらは、AMBE+2 の復号仕様書（`app/vendor/AMBE2_DECODER_SPEC.md`）の附録にある数値表から生成したもので、
  その数値表は TIA の規格から取得したデータを含みます（出典と取得の範囲は `app/vendor/SOURCES.md`、原資料の転載制限の記録は同 §3、現在の注意書きは `app/vendor/NOTICE.md`）。
- 配布への影響：配布したバイナリ（`v2026.12.19`）の既定の AMBE+2 デコーダー（`_ambe2phaseshelf.dll`）は、この表を使っています。このリポジトリのソースにも、この表が含まれます。
- 分かっていること：
  - 開発側の記録では、「数値表およびそれを含む成果物の配布条件の確認は未完了」で、「この未確認の表に対して、GPL の再許諾が完了したとは表示しない」としています（`app/vendor/NOTICE.md`）。
  - 規格の原本 PDF、全抽出テキスト、ページ画像は、成果物に含めていません。
  - 関連する特許の法的状態も、未判断です（`app/vendor/UNRESOLVED.md` の U-015）。
- 分かっていないこと：規格の発行元の条件のもとで、数値表（およびそれから生成した表）を、このように再配布してよいかどうか。
- **問い合わせ（2026-12-22 01:38 JST に送信。返信はまだありません）**：
  - TIA（標準化プロセスの窓口）宛て：(1) 規格由来の数値表を、独自開発のソフトウェアに取り込んで再配布してよいか、(2) 非商用のオープンソース（GPL-3.0）として配布してよいか、
    (3) 著作権上の許諾・追加の表示・別のライセンスが必要か、(4) 必要な場合、個人の非商用の開発者に適用される手続きと条件。対象は TIA-102.BABA-A（2014）、TIA-102.BABA-1（2009）、TIA-102.BABA（2003）から作った数値表。
  - DVSI（営業窓口）宛て：(1) 独自開発のソフトウェア復号器に、現在有効な DVSI の特許が及ぶか、(2) 個人の非商用の研究・実験にライセンスが必要か、(3) 独自開発の復号器のソースを GPL-3.0 で公開することに、DVSI の許諾が必要か、
    (4) 該当する特許番号と条件（日本・米国）、(5) 個人や非商用の研究向けの特別なライセンスの有無。
  - どちらも、非商用の個人の研究開発であること、この表の扱いが未確認であることをリポジトリに明記していること、必要な是正を行う用意があることを伝えています。
- 今後：返信の内容と、必要な対応（表の記述の整理、公開範囲の見直しなど）を、この文書とリポジトリの履歴に記録します。それまでの間、この表に対して GPL の再許諾が完了したものとは扱いません。

## 1. tokuder-neurodec

- 上流：https://github.com/tallcat4/tokuder-neurodec （作者の表示：tallcat4）
- ライセンス：GPL-3.0-or-later（上流 `pyproject.toml` の `license = "GPL-3.0-or-later"`、README の記載、同リポジトリの `LICENSE`）
- 利用した版：コミット `fcd92e9`（2026-10-31）。手元のクローン `D:\ai\tokuder-neurodec` の HEAD と、`tokuder_fec.py` の記載が一致。
- 利用した内容と改変（開発リポジトリの初出コミット日）：

| 本プロジェクトのファイル | 内容・改変 | 初出 |
|---|---|---|
| `vocoders/tokuder/tokuder48_causal_v1.tkw` | 上流の学習済みモデル `models/tokuder48_causal_v1.pt` の重みを float32 の生ファイルに書き出したもの | 2026-12-05 |
| `native_ui/src/tokuder_core.c`・`.h` | 上流の因果モデル（`tokuder48_causal_v1`）の C 言語での再実装（PyTorch なしで推論） | 2026-12-05 |
| `app/tools/export_tokuder_weights.py` | 上記の重みを書き出す変換スクリプト | 2026-12-05 |
| `app/core/protocol/tokuder_fec.py` | 上流 `tokuder_neurodec/fec.py`（TCH チャネル符号）を、最尤復号だけに縮小したもの | 2026-12-05 |
| `app/core/audio/tokuder_live.py`、`tokuder_worker.py` | 上流のモデルを受信機のライブ再生に接続する Python 実装 | 2026-12-05 |
| `native_ui/audio/tokuder_live.cpp`・`.hpp` | 同、C++ 実装 | 2026-12-12 |

- 学習データに JVS・JSUT が含まれる旨が上流 README にあります。再配布の可否は各データの条件に従います。【未確認：本プロジェクトとしての確認】

## 2. std-t98-tools（現 std-t98-tools-archive）

- 上流 URL：https://github.com/tallcat4/std-t98-tools （作者の表示：tallcat4。コミットの作者名は `tallcat4` 38 件、`tallcat` 20 件）
- ライセンス：GPL-3.0。手元のクローンの `LICENSE` は、同梱の `licenses/application-GPL-3.txt` と**バイト単位で一致**しました（通知の指摘どおり）。
- 利用した版：手元のクローン `D:\ai\rtlsdr\std_t98_decoder\gr_port`（`origin` は上記 URL）の HEAD は `4d2ab5e`（2026-09-14）で、履歴に通知が挙げた
  `c359d84`（2026-09-14 03:03、「Add a live squelch slider to the desktop GUI」）と `c8e9a2b`（2026-09-14 14:12、「Move the RF backend from SoapySDR to UHD…」）が含まれます。
  すなわち、利用したのは 2026-09-14 時点の std-t98-tools です。クローンの作業ツリーには、私自身の変更（`MM`/`AM` の未コミットの修正）が混じっているため、
  照合には HEAD のコミット済みの内容を使いました。
- 利用の記録（ソース中の記述）：
  - `post_decode.py`：「reuse: tallcat4/std-t98-tools（gr_port/）の protocol/crypto と …」
  - `demod_v2.py`：「tallcat4/std-t98-tools (GPLv3) source … verbatim port of firdes.py's rx-filter design」
  - `decode_voice.py`、`crack_own_secret_key.py`：std-t98-tools のプロトコル層・鍵探索クラスの再利用
  - Qt 版（`STD-T98_grport_win`）の設定の保存先 `QSettings("std-t98-tools", "receiver")`（レジストリ `Software\std-t98-tools\receiver`）
- 経緯：上流の `gr_port/` を取得して手元で改変・拡張し（Qt 版 `dist_grport_win/STD-T98_grport_win`）、2026-11-08 にネイティブ版へ必要なものを取り出して
  開発リポジトリ（Initial import）を始めました。
- なお、上流の HEAD（`4d2ab5e`）には `key_tool.py`（記録確認ツール）と `post_decode.py` はありません。これらは私が手元で作ったもので、上流の protocol/crypto を再利用しています
  （`key_tool.py` が過去の Python 版録音プレイヤーから移行したものという私の記憶は、出どころの資料ではまだ確認できていません）。

### 通知の根拠との照合

- 「`stack_supervisor.py` のコード片（7 行）」：上流 `core/pipeline/stack_supervisor.py` の `IMPORT_CHECK_CODE`（Python の import 確認用の 7 行の文字列）が、
  C++ の `native_ui/controller/stack_specs.cpp` の `kImportCheckCode` に、そのまま移されていることを確認しました。
- 「Python ファイル名 8 個」：`controller_native.exe` に、上流に実在するファイル名（`std_t98_gui.py`、`std_t98_multi_service_launcher.py`、`std_t98_channel_scope.py`、`std_t98_record_iq.py`、
  `std_t98_multi_audio_service.py` ほか）が文字列として入っています。`std_t98_gui.py`・`std_t98_multi_service_launcher.py` は `native_ui/controller/sdr_holders.cpp` の `kStackRoots` で、
  SDR を使用中の既存プロセスの判定に使っています。
- 上流のうち、`models/secret_voice/ambe2_ffnn.safetensors`、`ambe2_hybrid.safetensors` と、同 `.json` は、開発リポジトリの `app/models/secret_voice/` にバイト単位で同一のものが入っています
  （配布版のフォルダにはありません）。

### 対応表（上流 `4d2ab5e` のテキストファイル 59 件）

詳細は `compliance/std-t98-tools_correspondence.tsv`。要約：**同一 7 件**（`core/pipeline/runtime_status.py`、`core/protocol/rich.py`、`core/protocol/tch.py`、
`models/secret_voice/ambe2_ffnn.json`、`ambe2_hybrid.json`、`requirements-dev.txt`、`tests/test_sync_word_correlator.py`）、**改変 33 件**（行の一致率 0.97〜0.00）、**本プロジェクトに無い 19 件**
（GUI の `std_t98_gui.py`、`app/main_window.py` など）。一致率の高い例：`std_t98_multi_secret_service.py` 0.97、`ipc/transport/uds_seqpacket.py` 0.95、`core/pipeline/multi_stack_dashboard.py` 0.94、
`firdes.py` 0.89、`core/pipeline/stack_supervisor.py` 0.59（本プロジェクト側が 1,155 行に拡張）。

### その他の上流（tallcat4 の別リポジトリ）

- `std-t98-cracker`（https://github.com/tallcat4/std-t98-cracker 、GPL-3.0）：秘話の鍵探索の参照元。開発リポジトリの `app/core/crypto/native/README.md` に、
  C 実装は新規に書いたもので参照先のコードの転載・翻訳はしていないこと、ただし LFSR のマスクとオフセットなどの数値パラメータは、通信互換性のために `std-t98-cracker` のコミット
  `23430e8c8330078f6d758132bb6a1891ba7fdb06` に由来する値を維持していることが記録されています。以前は同リポジトリの Python モジュールを同梱していましたが、削除済みとあります。
  （別プロジェクト `esp32sdr` の `notices/std_t98_cracker_PROVENANCE.md` には、同コミットの Python モジュール 3 本を「変更なしでコピー」したとの記録があります。）
- `std-t98-receiver-sharp`（https://github.com/tallcat4/std-t98-receiver-sharp ）：参考プロジェクトとして記載。
- `pyambelib`（https://github.com/tallcat4/pyambelib ）：上流の AMBE 復号の依存先。本プロジェクトは独自の AMBE+2 実装（`app/vendor/ambe2`）を使うよう置き換えたと、`post_decode.py` に記載。

### 改変の内容と対応（C++ への移植ほか）

| 元 | 本プロジェクト | 改変 |
|---|---|---|
| 上流 `core/pipeline/stack_supervisor.py`（プロセス管理） | Python 版は拡張（599 → 1,155 行）。C++ 版 `native_ui/controller/supervisor`、`stack_specs`、`process` ほか | C++ への移植（設計：`CONTROLLER_CPP_DESIGN.md`）。import 確認コードは文字列のまま移植 |
| 上流の protocol / crypto / ipc / rf のモジュール（上記の対応表） | `app/core/*`、`app/ipc/*` | 改変・拡張。一部は C に移植（`native_ui/src`、`app/core/rf/chanbank`） |
| 上流 Qt GUI（`app/main_window.py` ほか） | 取り込んでいません（ネイティブ版は Dear ImGui の独自 GUI） | 設定の保存先を、レジストリから `config/settings.json` へ変更（README「Qt 版から変えたこと」） |
| （私の作）`key_tool.py` | `native_ui/keytool/*` | Python（Tk）から C++（Dear ImGui / Direct3D 11）への移植 |

- 移植の日付は、開発リポジトリの履歴（2026-11-08 以降）と、各ファイルの初出コミットで確認できます。

## 3. その他の第三者ソフトウェアとデータ

`licenses/THIRD_PARTY.txt` に、実行時に使うコンポーネント（Dear ImGui、nlohmann/json、FFTW、libusb、librtlsdr、libhackrf、PortAudio、MSVC ランタイム）を記載しています。
ソース中に取り込んだものは `app/vendor` と `native_ui/vendor` にあり、各ライセンスを同じ場所に置いています。2026-12-22 に、次を確認しました（上流の記載による）。

| 対象 | ライセンス（確認した記載） | 備考 |
|---|---|---|
| ambe2-neurodec（`app/vendor/codec_compare/sources/ambe2-neurodec`、重み `ambe49_causal_v1.pt`） | コードは GPL-3.0-or-later。同梱：ambe2-c（MIT、blip25-vocoder の派生）、FocalCodec の一部（Apache-2.0） | 学習データ：LibriSpeech（CC BY 4.0）、ボコーダー部の事前学習に VCTK（CC BY 4.0）、JVS、JSUT。重みの扱いは tokuder と同じ上流の注記（`vocoders/tokuder/NOTICE.md` 参照）。「AMBE」「AMBE+2」は DVSI の商標で、AMBE+2 には特許がある（US 8,359,197 ほか）と上流が記載 |
| tokuder-neurodec の重み（`vocoders/tokuder/*.tkw`） | コード GPL-3.0-or-later。重みは上流の注記による | JVS（非商用・研究目的に限る、再配布不可）、JSUT（配布元の規約）を学習に使用。上流の見解は `vocoders/tokuder/NOTICE.md` に転記。「TOKUDER」はアイコム株式会社の登録商標 |
| mbelib（`.../sources/mbelib`） | ISC ライセンス（`COPYRIGHT` に全文） | 比較用。`mbelib-neo`、`opendmr`、`pffft`、`ambe2-c` にも各 `LICENSE` あり |
| DeepFilterNet3（`app/vendor/deepfilternet`） | MIT OR Apache-2.0（© 2021 Hendrik Schröter。`LICENSE-MIT`、`LICENSE-APACHE` を同梱） | `denoiser_model.onnx` は https://huggingface.co/kimtos-labs/denoiser-dfn3 から取得（SHA-256 は `README.md` に記録） |
| RALCWI の試験用コーデック（`app/vendor/ralcwi*`、`research/ralcwi`） | GPL-3.0-only（独自のコード） | 「手元の ALINCO DJ-DP10 を使った自前の測定だけ」から作ったと `NOTICE.md` に記載。RALCWI の仕様書・特許・文献は使っていない |
| 秘話の学習済みモデル（`app/models/secret_voice/*`） | 上流 std-t98-tools（GPL-3.0）と同一のファイル（SHA-256 一致）。モデル個別のライセンス記載は上流にもない | 上流 README に「学習済みモデルは同梱済み」とのみ記載 |
| AMBE+2 の復号表（`app/vendor/ambe2/_tables.py`、`c/ambe2_tables.h`） | TIA 規格の数値表から生成。**配布条件は確認中**（上の「確認中の事項」、`app/vendor/NOTICE.md`） | 規格の原本 PDF・全抽出テキスト・ページ画像は含めていない。特許の法的状態は未判断（`UNRESOLVED.md` U-015） |

## 4. 今後の作業

1. std-t98-tools の上流 URL、著作権表示、利用した版を確認し、1 節と同じ形式の対応表を作る。
2. 各ソースファイルの冒頭に、原著作物の著作権表示と、改変した旨・日付を入れる（現在は入っていません）。
3. 配布バイナリに対応するソースの再構成（`SOURCE_PROVENANCE.ja.md`）の差を、可能な限り詰める。
