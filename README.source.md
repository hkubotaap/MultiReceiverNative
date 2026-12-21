> **このリポジトリについて（2026-12-22）**
> `v2026.12.19` として配布したバイナリ（Windows x64）に対応するソースを、開発用リポジトリの履歴から再構成したものです。配布時点の作業ツリーは保存されておらず、**完全には一致していません**。
> 方法・結果・差・未確認の事項は [`compliance/SOURCE_PROVENANCE.ja.md`](compliance/SOURCE_PROVENANCE.ja.md)、
> 原著作物の表示と改変の内容は [`compliance/NOTICE_AND_MODIFICATIONS.ja.md`](compliance/NOTICE_AND_MODIFICATIONS.ja.md)、
> 公開前の点検は [`compliance/PRE_RELEASE_REVIEW.ja.md`](compliance/PRE_RELEASE_REVIEW.ja.md)、説明文は [`compliance/PUBLIC_STATEMENT.ja.md`](compliance/PUBLIC_STATEMENT.ja.md) にあります。
> ライセンスは GPL-3.0（[`LICENSE`](LICENSE)）。上流：[tallcat4/std-t98-tools](https://github.com/tallcat4/std-t98-tools)、[tallcat4/tokuder-neurodec](https://github.com/tallcat4/tokuder-neurodec)。
> 配布版では、秘話の鍵探索・RALCWI・追加の AMBE+2 エンジンの**コードはバイナリに含まれていました**（モデルを同梱せず、実行時の設定で無効にしていました）。このソースは、それらも含みます。
> 既定の AMBE+2 の復号表（TIA 規格由来）の配布条件は未確認です。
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

# DCR Receiver

音声再生エンジンの選択、順次・同時再生、音声出力の処理分離については
[リアルタイム音声](app/LIVE_AUDIO.md)を参照してください。

ボコーダは開発版・配布版とも `vocoders/` に配置します。[配置と更新手順](vocoders/README.md)。
本プロジェクトの `Update_Distribution.bat` で、採用モデル・推論コード・アプリ・同梱Pythonを
`D:\STD-T98_grport_win` へ一括更新し、SHA-256で一致を検証します。設定と受信データは保持します。

STD-T98（デジタル簡易無線）多チャンネル受信機のネイティブ版です。
画面は C++ / Dear ImGui / Direct3D 11、受信・復号・音声・利用監視は Qt を使わない Python のコントローラーとサービスです。
2026-11-08 に STD-T98_grport_win（Qt版）から、ネイティブ版に必要なものだけを取り出して作りました。

すべてのパスはこのフォルダからの相対で決まります。フォルダごと別の場所へ移しても動きます。

## 起動

| ファイル | 内容 |
|---|---|
| `DCR_Receiver.bat` | 受信画面。「受信開始」で SDR を開きます |
| `DCR_Receiver_demo.bat` | 模擬受信（97ch のデモ）。SDR を開かず、`config/` と `data/` に書き込みません |
| `DCR_Replay.bat` | 表示の再生だけ（`native_ui/data/demo.t98ui`）。Python は使いません |
| `RALCWI_Preview.bat` | RALCWI の録音（.t98raw / EDU .jsonl）をドラッグすると音程確認用の近似音を作ります（試験） |

## 設定とテスト・解析

「音声設定…」は「再生」「音質・補間」「RALCWI」「録音」「チャンネル」「通知」「無線機入力」のタブで設定します。
録音の保存先は「録音」にあります。「設定」は受信条件の変更に使い、ゲイン比較・アイパターン・IQ記録・
フレーム解析・データ解析・無線機の試験音・テスト通知は、メイン画面の「テスト・解析…」から開きます。
通知音は「音声設定…」→「通知」で、Windows標準の5種類または任意のPCM WAVファイルを選べます。

帯域には次の同時受信用項目を追加しています。分割版も引き続き選べます。

- `142/146MHz コミュニティ無線（18ch）`: HackRF等で入力8 MS/s以上、1024分割（6.4 MHz）。RTL-SDRでは従来の片側9chを使用します。
- `148–149.9MHz 国交省K-λ候補（305ch）`: 登録済みの4分割の候補範囲をまとめて監視します。512分割（3.2 MHz）、入力はHackRFで最低4 MS/s、RTL-SDRで最低3.2 MS/sです。正式なチャンネル割当・実機の復号を確認したものではありません。

## フォルダ構成

```
DCR_Receiver/
  DCR_Receiver.bat ほか    起動用
  app/                     Python: コントローラー、受信サービス、記録確認ツール、テスト
    tools/                 起動・ビルド・検証（run_native_receiver.py, native_controller.py, build_native_ui.py ...）
    core/ app/ ipc/ vendor/ models/ devices/
    tests/
  native_ui/               C++ 画面のソース、同梱ライブラリ、デザイン資産、ビルド済み bin/
  research/ralcwi/         RALCWI 音程確認（試験）のモデルとコード（研究用からの抜粋）
  python/                  同梱 Python 実行環境（Git 管理外）
  config/                  設定（Git 管理外。初回の設定変更で作られます）
    settings.json            画面の設定（旧 Qt 版のレジストリ設定に相当）
    profiles/*.toml          SDR プロファイル
  data/                    受信データ（Git 管理外）: rec/ raw/ edu/ monitor/ audio_settings.json など
```

設定とデータは Qt 版（レジストリ `std-t98-tools\receiver`、`~/.config/std-t98/profiles`、`std98_data/`）とは別です。
Qt 版の SDR プロファイルを使う場合は、`%USERPROFILE%\.config\std-t98\profiles\*.toml` を `config\profiles\` にコピーして、
画面のプロファイル欄で選んでください（RTL-SDR の周波数補正などはプロファイルに入っています）。

## SDR（RTL-SDR・HackRF）

SDR は SoapySDR を通さず、librtlsdr と libhackrf を直接使います（`app/core/rf/sdrio`）。対応は RTL-SDR と HackRF だけです。
USB の受信スレッドが約1秒分のリングに IQ を入れ、フローグラフはそこから読みます（リングが満杯のときは新しい分を捨てて、
「SDRあふれ」として数えます）。プロファイルの `driver` は `rtlsdr` か `hackrf`、機器は `device_args = 'serial=...'`
（または `index=0`）で選びます。ライブラリを作り直すとき（MSVC が必要）:

```
app\core\rf\sdrio\build_sdrio.bat
```

## ビルドと確認

ネイティブ画面（MSVC、CMake、Ninja が必要。ビルド後に ctest を実行します）:

```
python\python.exe app\tools\build_native_ui.py
```

確認:

```
python\python.exe -B app\tools\verify_native_controller.py --out <出力フォルダ>
python\python.exe -B app\tools\verify_native_ui.py --out <出力フォルダ>
cd app && py -3.12 -B -m pytest -q tests
```

同梱 Python には pytest が入っていないため、テストは pytest の入った Python 3.12 で実行します
（GNU Radio を使うテストはその環境では読み込めずにエラーになります。Qt 版でも同じです）。
`tests/test_key_tool_ui.py` は Tk の画面を開くので、PC を操作していないときに実行してください。

## AMBE+2 コーデック比較のニューラルボコーダ（GPU/CPU）

記録確認ツールの「AMBE+2コーデック比較」で「ニューラルボコーダ (ambe_ai・GPU/CPU)」を選べます。
`vocoders/ambe_ai` の学習済みニューラル復号器を、対応GPUがあればGPU、なければCPUで実行します。
開発用の参照先を変える場合は環境変数 `AMBE_AI_ROOT` を指定します。
GPU比較では録音の全フレームが分かっているので、状態リセットの区切りごとに時間まとめ版
（`device_waveform.DeviceWaveformDecoder.decode_chunk`、同じ因果モデル）でまとめて処理します。
1フレームずつの CUDA Graph 版（`graph_waveform.CudaGraphWaveformDecoder`）もワーカーに残してあります。

- 使うモデルは ambe_ai の `VOCODER_HANDOFF.md` が指定する最新の評価済み版（2026-11-08、人の録音25.62時間で学習）。
  `tmp/human_speech_20261108/training_gpu/frozen_selection.json` の base・envelope・voice を一組で読み、記録されたハッシュを確認します。
  別のモデルにするときは `AMBE_AI_SELECTION` に、ambe_ai からの相対パスで同じ形式の JSON を指定します。
- 移植確認（2026-11-08）: ambe_ai の CPU 基準（`refined_infer.py`、日本語開発音声609フレーム）との差は相対RMS 0.14%、
  途中から先の入力を変えてもそれ以前の出力は不変（因果的）、リセット後は同じ出力。

- CPUでは同梱Pythonを使います。CUDA版PyTorchのPythonがあればGPUを使用します。
  実行環境は `DCR_NEURAL_PYTHON`、CPU/GPUの指定は `DCR_AMBE_DEVICE=cpu/cuda/auto` で変更できます。
- 採用重み・推論コード・ライセンス表示は `vocoders/ambe_ai` に同梱します。権利に関する記録は同梱NOTICE.mdに保持します。
- 入力は他の方式と同じ INFO49。ニューラル復号器は通常の音声フレームだけを扱い、トーン・消失・無音などの特殊フレームは
  無音を返して「UNSUPPORTED」と数えます（状態は進めません）。
- ワーカーの起動（PyTorch とモデルの読込）に約3.5秒かかるため、比較画面を開いた時点で裏で起動し、同じ記録確認ツールの中では使い回します
  （`DCR_NEURAL_PREWARM=0` で先行起動しない）。計測値（ms / 20ms）にはプロセス間のやり取りが含まれます
  （RTX 4070：長い区間 約0.17 ms、実録音 約0.35〜0.4 ms。1フレームずつの版は約0.65〜0.8 ms）。
- 時間まとめ版は CPU 基準との差が相対RMS 0.13%（1フレームずつの版 0.14%）、因果性・再現性を確認済み（2026-11-08）。
- GPU を使うテストは `DCR_NEURAL_GPU_TEST=1` を指定したときだけ実行します。

## AMBE+2のNCD-Stream比較

AMBE+2コーデック比較には **NCD-Stream（ニューラルコードブック・GPU/CPU）** もあります。
CUDA対応GPUが使える場合は自動でGPUを使い、使えない場合はCPUで復号します。
`vocoders/ambe_ai` の選択済みコードブックを使い、INFO49を20msずつ復号します。比較対象と軟判定FECのチェック状態は保存します。
設定・モデルの参照先は [コーデック比較](app/CODEC_COMPARISON.md) を参照してください。
比較試聴は音量一致が既定ONです。方式ごとの補正量を表示し、保存時には音量一致版WAVも追加します。

**NCD-LUT v2（学習コードブック・C/CPU）** は日本語重点版のCバックエンドです。同梱 `vocoders/ambe_ai` の固定済み `scale1024_context50_cold0.npz` と検証済み `ncd_lut_cpu.dll` を読み、表参照・線形予測・C版の波形合成と入力検査で復号します。受信時のニューラル推論は使いません。
同じINFO49による比較試聴、匿名A/B、WAV・評価JSON保存に対応し、表と実装のSHA-256を記録します。設定は [コーデック比較](app/CODEC_COMPARISON.md) を参照してください。

録音ライブラリは既存の「記録確認…」画面を使います。音声バッファ・逐次追記・シーク・音量処理・PortAudioへの出力コールバックをCへ移し、既存の再生バーとスピーカー選択から利用します。C部品が利用できない場合や専用の出力設定を使う場合は、従来の出力処理で再生します。

声織 C版を選択した録音ライブラリの「受信と同じ処理」では、受信時ミュート・受信側AGC・AI雑音除去が無効の場合、T98RAW読込・誤り訂正・秘話解除・品質判定・音声合成・48 kHz変換をCで実行します。EDU付帯情報はC++の内部DLLで一度だけ解析し、復号用スナップショット、再生バッファの長さ、設定の効果表示に共用します。通常試聴のRAW/EDU解析、固定音量・CRC加工もCへ接続しました。録音とライブの聞き取り調整、ライブ用音量自動調整もCを使います。GUI・データ形式の変換・設定・索引・受信制御などにはPythonが残ります。既存UIとコーデック選択は維持します。

**声織（こえおり / Koeori）** は、MultiReceiver Nativeの「AMBE+2 再生エンジン」で選べる独自の受信ボコーダです。保存設定のIDは `ncd-lut-v3` です。このNCD-LUT v3実装はv2と同じ学習表を使い、INFO49からPCMまでの1フレーム全体をCで処理します（`ambe_ai/tmp/ncd_lut_v3_build_20261111/ncd_lut_cpu.dll`）。v2との差はPCM16最大1 LSBです。比較の既定ではv3をONにし、v2はOFFにしました（保存済みの選択は維持します）。

**ambe2-neurodec（ニューラル復号器・GPU/CPU）** は [tallcat4/ambe2-neurodec](https://github.com/tallcat4/ambe2-neurodec)（GPL-3.0-or-later）の `ambe49_causal_v1` です。受信ビットと参照復号器の出力からニューラルで音声を再構成します。ソース・重み・参照復号DLLを `app/vendor/codec_compare/sources/ambe2-neurodec` に同梱し、CUDA対応GPUがあれば自動で使い、なければCPUで復号します。1フレーム(20ms)先読みです。詳細は [コーデック比較](app/CODEC_COMPARISON.md) を参照してください。

## 記録確認ツールの RALCWI 再生（RALCWI AI）

記録確認ツールで RALCWI の録音を再生すると、`vocoders/ralcwi_ai`（開発用の別の場所は `RALCWI_AI_ROOT`）の
ニューラル RALCWI 復号器で音声にします（従来の試験合成からの置き換え）。2026-11-09 から受信中のライブ再生・録音 WAV でも使います
（音声設定 `ralcwi_ai_live`、既定 ON。`DCR_RALCWI_AI_LIVE=0` で従来の試験合成。最初の RALCWI 通話でワーカーを裏で起動し、起動するまでは試験合成）。

- 採用重み: `tmp/wave_release_ja_v6/decoder.pt`（ニューラルボコーダv6。SHA-256 `87a1bdfa…8643`、hidden 512・GRU 3層・6ブロック）。
  v5Lと同じ構造に、新規収集のv6データ（CV27日本語）を加えて再学習したもの。開発群87発話で STOI 0.7212 / eSTOI 0.5547、v5L（0.7228 / 0.554）は上回っていない。
  補正遅延は0（v6では再走査していない）、新testは未採点、実機互換は未検証。配布時は重みを `vocoders/ralcwi_ai` に同梱します（`RALCWI_AI_CHECKPOINT` で変更）。
  利用者の指示（2026-11-20）で、ニューラルv2/v3/v4a/v5L・CD-LUT-RALCWI v1・符合表(v5L)・実測符合表(旧版)とその重み・表は受信機から削除しました
  （重みは D:\ai\RALCWI_AI\tmp に残っています）。ライブ選択は `ralcwi_playback_engine = neural_v6` または `codebook_slots` / `codebook_radio`、既定（auto）はv6。
- `python -m ralcwi_ai stdio` のワーカーを1つ起動し、録音ごとにセッションを開閉します。初回だけ約3秒かかります。
  Python は `DCR_NEURAL_PYTHON`、同梱Pythonの順に探します。同梱環境がない開発時にだけ従来の設定へフォールバックします。CPU 実行が既定（`RALCWI_AI_DEVICE=cuda` で GPU）。
- 入出力は 36バイト/80ms → 8kHz mono int16 640標本、先読みなし。秘話・データ・コーデック識別は受信側の既存判定のまま。
- 送る前に受信側の1〜2ビット訂正（音声設定「RALCWI：1〜2ビットの誤りを直す」、既定ON）を掛けます。検査行列は RALCWI AI と同一
  （実パケット51,906個で判定一致）。訂正後も検査が成立しないパケットと欠落は無音になります（前の音では補いません）。
- 軟判定の訂正（音声設定「RALCWI：軟判定で3ビット以上の誤りも直す（試験中）」、既定OFF）: 受信機は RALCWI フレームの
  288ビット分の軟判定値を音声側へ渡し、edu に `soft_bits`（int8×288 の hex）として記録します。訂正は Chase 復号
  （確からしさの低い検査対象8ビットの反転を全組み合わせで試し、1〜2ビット訂正と組み合わせて最小コストの候補を採用）。
  符号表・RALCWI AI・受信中の再生の全経路で使えます。軟判定値はこの版以降の受信・録音にだけあります。
  評価（2026-11-08、実パケットを4値FSKの雑音モデルに通した模擬）: SNR 13.9 dB で救えたパケット 硬判定72.7%→99.1%、
  12.2 dB で 13.7%→62.3%、誤訂正は全条件 22,500回で0件。実電波での評価は未実施。
- 学習は DCR-PTT 試験符号器の出力によるもので、実機 RALCWI との互換性は未検証です。
- RALCWI_AI が見つからないときは理由を表示して従来の試験合成で再生します。`DCR_RALCWI_AI=0` で常に従来方式。
- 確認（2026-11-08）: 実録音75パケットで RALCWI_AI 本体の直接 API と出力が完全一致。
- 「補助解析・ログ」タブ →「補助解析」→「RALCWIデコーダ比較（符号表／ニューラル）」で、選んだ RALCWI 録音を
  符号表（試験合成・今の音声設定）と RALCWI AI に同じ経路で通し、検査成立数・音声を出した区間・音量・処理時間を並べ、
  試聴（0〜400%）・匿名A/B試聴・WAVと評価JSONの保存ができます。

## Qt 版から変えたこと

- 設定: レジストリから `config/settings.json` へ。プロファイルの場所はフォルダからの相対パスで保存します。
- プロファイル: `config/profiles/`。受信データの既定: `data/`（旧 `std98_data/`）。
- AMBE+2 / RALCWI のコーデックは同梱版（`app/vendor`）だけを使います。開発用に別の場所を使うときは
  `STD_T98_AMBE2_PATH` / `STD_T98_RALCWI_PATH` を指定します。
- 受信品質のレベル計算（`channel_levels`）を Qt のスペクトラム表示から `core/rf/spectrum.py` に移しました。
- `build_native_ui.py` は、デザイン資産の書き出し元である Qt 版のソースとの照合を行いません（資産自体のハッシュは確認します）。

ネイティブ版の移植記録は `native_ui/CONTROLLER_MIGRATION.md`、デザインの互換基準は `native_ui/DESIGN_COMPATIBILITY.md` にあります。

## 受信中の自動スリープ抑止

「設定」の上部にある「受信中はスリープしない」で切り替えます。既定はONで、受信中にも反映します。
受信中だけWindowsのSystemRequiredリクエストを保持し、停止・終了時に解除します。
画面の自動消灯や、利用者が選ぶスリープ・ふたを閉じる操作は変更しません。
Windowsの電源ポリシーによる制限は維持します（[PowerSetRequestの仕様](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-powersetrequest)）。
設定は `config/settings.json` の `power/prevent_sleep` に保存します。
