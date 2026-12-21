# MultiReceiverNative

Windows x64向けの、STD-T98（デジタル簡易無線）多チャンネル受信機のネイティブ版です。

> ## このリポジトリについて（2026-12-22 更新）
>
> このリポジトリは、2026-12-19 に `v2026.12.19` として **ソースなしの配布版**（バイナリのみ）として公開していました。
> ソースコードの提供を伴わない配布に問題があったため、2026-12-21 に非公開とし、配布を停止しました。
> **配布したバイナリに対応するソースを、このリポジトリに追加しました。** お詫びと経緯、対応の内容は下記の文書にまとめています。
>
> - 経緯とお詫び、対応、現在の状況：[`compliance/PUBLIC_STATEMENT.ja.md`](compliance/PUBLIC_STATEMENT.ja.md)
> - 対応ソースの再構成の方法・結果・**配布時点のソースと完全には一致していない点**：[`compliance/SOURCE_PROVENANCE.ja.md`](compliance/SOURCE_PROVENANCE.ja.md)
> - 原著作物（[tallcat4/std-t98-tools](https://github.com/tallcat4/std-t98-tools)、[tallcat4/tokuder-neurodec](https://github.com/tallcat4/tokuder-neurodec)）の表示と、改変の内容：[`compliance/NOTICE_AND_MODIFICATIONS.ja.md`](compliance/NOTICE_AND_MODIFICATIONS.ja.md)
> - 公開前の点検と、未確認の事項：[`compliance/PRE_RELEASE_REVIEW.ja.md`](compliance/PRE_RELEASE_REVIEW.ja.md)、[`compliance/STATUS.ja.md`](compliance/STATUS.ja.md)
> - ライセンス：GPL-3.0（[`LICENSE`](LICENSE)）
> - 開発用の説明（ビルド方法・構成など）：[`README.source.md`](README.source.md)、[`RECONSTRUCTION.ja.md`](RECONSTRUCTION.ja.md)
>
> 配布版のバイナリには、秘話の鍵探索・RALCWI・追加のAMBE+2エンジンの**コードが含まれていました**（モデルを同梱せず、実行時の設定で無効にしていました）。公開時の「非同梱」という説明は、この点で正確ではありませんでした。
> このソースには、それらのコードも含まれています。既定のAMBE+2の復号表（TIA規格由来）の配布条件は、**確認中**です（[`compliance/NOTICE_AND_MODIFICATIONS.ja.md`](compliance/NOTICE_AND_MODIFICATIONS.ja.md#確認中の事項ambe2-の復号表tia-規格の数値表から生成したもの)）。

## 概要（できること）

SDR（RTL-SDR・HackRF）につないで、デジタル簡易無線（STD-T98）の電波を**たくさんのチャンネルをまとめて同時に**受信し、通話を聞いたり、記録して後から調べたりするためのWindows用ソフトです。

- **聞く**: 受信中のチャンネルを一覧で見ながら、通話をそのまま再生できます。聞きたいチャンネルだけ選ぶ・除外する・優先する、といった切り替えもできます。
- **見る**: 電波の強さ（スペクトラム・ウォーターフォール）と、チャンネルごとの受信履歴や状態（周波数・CRC・UCなど）を画面で確認できます。
- **記録する**: 受信した通話を自動で保存します。
- **調べる**: 保存した記録を日付・チャンネル・欠落の多さなどで絞り込み、並べ替えて、再生できます。一覧の「種別」で、音声の通話かデータ通信かを再生前に見分けられます（次回配布版から）。
- **離れて使う**: 別のPCのSDRの受信を受け取る、ブラウザーから記録を見て聞く、といった使い方もできます。
- **調整する**: アイパターンやゲインの表示で、受信の状態を見ながらSDRの設定を詰められます。

録音・設定はすべてこのフォルダの中に保存され、フォルダごと別の場所へ移せます。受信の可否や品質はSDR・アンテナ・場所によって変わります。

## ダウンロード

配布版のバイナリ（`v2026.12.19`）は、2026-12-21 に配布を停止しています。ソースからビルドしてください（ビルド方法は [`README.source.md`](README.source.md)）。

## ソースからビルドして動かす

このリポジトリには、ビルド済みの exe・dll は含まれません。**ビルドして、必要な部品をそろえてから**、`DCR_Receiver.bat` などを実行します。
ビルド前に `DCR_Receiver.bat` をダブルクリックすると、`The Python runtime was not found` と表示されて止まります（`native_ui\bin\multireceiver_launcher.exe` が無いため）。

動作確認（2026-12-22、GitHub から新しくクローンして実施）：ビルド、`ctest`（25 件）、`DCR_Receiver_cpp_controller.bat` と `DCR_Receiver_demo.bat` の起動、録音の復号は確認済みです。
SDR（RTL-SDR・HackRF）を接続した実際の受信、スピーカーへの音声出力は、確認していません。詳細は [`compliance/SOURCE_PROVENANCE.ja.md`](compliance/SOURCE_PROVENANCE.ja.md)。

### 必要なもの

- Windows x64、Visual Studio の C++ ビルドツール（MSVC。2026-12-22 の確認は 14.51）、CMake、Ninja。
- `rf_backend.exe` のビルド用に、FFTW のヘッダー（`fftw3.h`）がある環境（radioconda などの環境の `Library\include`）。
- AMBE+2 の DLL のビルド用に、MinGW の gcc（例：radioconda の `Library\mingw-w64\bin\gcc.exe`）と、Python 3。
- 実行時の DLL（librtlsdr、libhackrf、libusb、FFTW、pthreads、MSVC ランタイム）を入れた **`python\Library\bin`**（第三者のファイルのため、このリポジトリには含みません。配布版の `python` フォルダと同じ構成）。
- SDR のプロファイル **`config\profiles\*.toml`**：機種ごとの雛形が `app\devices\`（`rtl-sdr.toml`、`hackrf.toml`、説明は `app\devices\README.md`）にあります。画面の「New from device…」でも作れます（雛形から作る手順は、この版では未検証）。

### 手順（「x64 Native Tools Command Prompt」などで）

```
cmake -S native_ui -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build
ctest --test-dir build
```

1. 上のビルドで、`native_ui\bin` に `controller_native.exe`、`multireceiver_native.exe`、`radio_bench_native.exe`、`rfplan_plan.exe` ができます。
   **`build` フォルダにできる `audio_service_native.exe`、`multireceiver_launcher.exe`、`recording_tool_native.exe`、`web_receiver_native.exe`（秘話の鍵探索を使うなら `secret_service_native.exe`）を、`native_ui\bin` にコピーしてください。**
   同時に、プロトコルサービスなどが `app\core\native` に、ハッシュ付きの名前で配置されます。
2. `app\core\rf\sdrio\build_sdrio.bat` を実行します（`sdrio.dll`）。
3. `app\core\rf\chanbank\build_chanbank.bat <FFTW を含む環境のフォルダ>` を実行します（`chanbank.dll`、`rf_backend.exe`）。
4. `python app\vendor\tools\build_c.py --cc <gcc.exe のパス> --variant phase` を実行します（`app\vendor\ambe2\_ambe2phaseshelf.dll`）。
5. `python\Library\bin` と `config\profiles` をそろえます（上の「必要なもの」）。

### 起動

| ファイル | 内容 |
|---|---|
| `DCR_Receiver.bat` | 受信画面。「受信開始」で SDR を開きます |
| `DCR_Receiver_cpp_controller.bat` | 同上（C++ のコントローラーを指定） |
| `DCR_Receiver_demo.bat` | 模擬受信（97ch のデモ）。SDR を開かず、`config\` に書き込みません |
| `DCR_Replay.bat` | 表示の再生のみ（`native_ui\data\demo.t98ui`） |

## 画面イメージ

### 受信画面

![受信画面の模擬表示](docs/images/main.png)

スペクトラム、ウォーターフォール、チャンネル別の受信履歴と状態カードをまとめて表示します。画像は同梱の表示デモを再生したものです。実際の電波受信や受信性能を示す画像ではありません。

### 記録確認ツール

![記録確認ツールの模擬データ一覧](docs/images/recordings.png)

日時、チャンネル、周波数、長さ、UC、CRC、欠落などを一覧で確認し、記録を選んで再生できます。画像は説明用の模擬データで、実際の受信記録や個人情報は含みません。

## 主な機能

| 機能 | 内容 |
| --- | --- |
| 受信操作 | 受信の開始・停止、プロファイル選択、ゲイン・AGC・スケルチ・音量の調整 |
| チャンネル表示 | 周波数、受信状態、CRC、UCなどをチャンネル別カードで表示。選択・除外・ソロ・優先設定に対応 |
| RFの可視化 | スペクトラム、ウォーターフォール、チャンネル別受信履歴の表示 |
| 音声再生 | 同梱の既定AMBE+2エンジンによる受信音声・記録音声の再生 |
| 記録の検索・確認 | 日付や条件による絞り込み、並べ替え、欠落率や最長欠落などの確認 |
| 記録の再生操作 | 再生・停止、シーク、音量調整、連続再生、音量自動調整 |
| 詳細の読み込み | SQLiteの索引を使い、読み込み済みの詳細を再利用。追加・変更された記録を更新 |
| 記録の種別（次回配布版から） | 一覧に「種別」列（音声・データ・制御）を追加。データ通信の記録を事前に把握し、種別で絞り込み・並べ替え |
| GPS・GNSS解析の対象検索（次回配布版から） | 日を指定して対象の記録を探す（既定は最新の1日、全期間も選択可）。過去の検索結果はSQLiteの索引に保存して再利用 |
| 受信調整・監視 | アイパターンやゲインなどの監視画面で受信状態の調整を支援 |
| 無線機接続 | 音声デバイスの選択、入力レベル・ピーク・クリップの確認 |
| RF配信・Web画面 | ネイティブRF配信機能と、ブラウザー用の記録確認・音声再生画面 |

初回の記録一覧表示では詳細索引を作成するため、記録量によって時間がかかります。以降は索引を再利用します。利用できる項目や取得できる情報は、選択したプロファイルと記録内容によって異なります。

## 同梱内容（配布版のバイナリについての、公開時の説明）

- ネイティブ受信画面・記録確認ツール・RF配信・無線機接続
- 既定のAMBE+2再生エンジン
- 必要な実行時DLL、実行用画面資産、ライセンス文書

RALCWIボコーダー、追加AMBE+2エンジン、Python本体、研究用・AI音声強調モデルは同梱しません（モデルとPython本体は同梱していませんが、これらの機能のコードは配布版のバイナリに含まれていました。上記の注記を参照）。
個人設定、受信・録音データ、実行中の管理ファイルも含みません。
python フォルダーには実行時DLLだけを配置しています。

Windows標準の日本語フォントと、SDRに対応したUSBドライバーが必要です。
ライセンス文書はZIP内の licenses を参照してください。

各Releaseの .sha256 ファイルと、展開後の manifest.json でファイルを照合できます。

記録確認画面には再生エンジンの選択欄やAI強調などの項目が残っていますが、この配布版で利用できる音声エンジンは既定AMBE+2のみです。RALCWI音声は再生できません。追加エンジンやAIモデルも同梱していません。
