# STD-T98 AMBE+2コーデック比較

独自コーデックの**位相再構成＋高域補正版**を、Multi Receiverのリアルタイム再生・秘話解除後の再生・WAV録音・記録確認ツールの通常再生の既定に採用しています。従来の参照版と変更前C版も保存しています。追加の互換コーデックは記録確認ツールの比較画面で使用します。

反映にはMulti Receiverと記録確認ツールを終了して開き直してください。`STD_T98_AMBE2_BACKEND=c`（または `reference`）で従来の参照C版、`python` でPython参照版を使用できます。未指定時は位相再構成C版 → 参照C版 → Python参照版の順で利用可能な実装を選びます。音声ビット解析の数式・内部状態の研究表示は、引き続き明示的なPython参照プロファイルを使用します。

高域シェルフを位相再構成・軽量再生APIとマージしました。**Multi Receiver → 音声設定… → 音質・補間 → AMBE高域補正** でON/OFFを保存でき、受信中の通常音声・秘話再生・以降のWAV録音に反映します。既定はONです。通話の復号状態を引き継いで切り替え、2.5〜3.8kHzを補正（3.0〜3.6kHzは+2.5dB）します。

記録確認ツールでは **受信と同じ処理 → AMBE高域補正** で切り替え、**ブラインド比較** でもこの項目のON/OFFを比較できます。未設定時はONで、通常処理での再生も位相再構成＋高域補正を使います。明示的に保存したOFFは保持します。コーデック比較では「位相再構成・補正OFF」と「位相再構成＋高域補正・既定」を選択すると、匿名A/B試聴の初期候補になります。補正の選択はこの比較画面から受信設定へ保存されません。

## 操作

1. 記録確認ツールを開き直し、比較したい録音を選択します。
2. **補助解析・ログ → 補助解析 → AMBE+2コーデック比較** を開きます。
3. 比較する実装、試聴キー、硬判定／記録済み軟判定、測定回数を選び、**比較を実行** を押します。
4. 表で実装を選択して **選択した実装を試聴**。行のダブルクリックでも試聴できます。
5. **全方式のWAV・評価JSONを保存…** で、保存先内の新しい `ambe_compare_*` フォルダに保存します。

比較対象・「記録済み軟判定FEC」・「音量をそろえる」のチェック状態は、変更時に `config/codec_compare.json` へ保存し、次回も復元します。
利用不可の実装は選択を無効にして表示しますが、保存済みの選択は保持します。

通常の試聴は **音量をそろえる** が既定ONです。方式ごとに固定倍率で区間RMSを合わせ、表の **試聴補正 dB** に補正量を表示します。
目標は-23 dBFSで、どの方式もピークが95%以内に収まるよう共通の目標値を下げます。全体の聴取音量は **試聴音量** で調整できます。
ON/OFFの変更に再デコードは不要です。ONで保存すると、各方式の `*_matched.wav` と倍率・目標RMS・無音判定を評価JSONに追加します。

音質を比べるときは **匿名A/B試聴…** を使います。候補2つと開始秒・長さを選ぶと、同じ区間をRMS一致・固定倍率・共通の飽和防止条件で再生します。A/Bの割当てはランダムです。「聞き取りやすさ」を選んで判定を記録すると実装名が表示されます。判定・実装の割当て・倍率・区間・試聴PCMハッシュは親画面の評価JSONに保存されます。元のPCMと速度・音量の測定値は保持します。キー・条件変更時には古い匿名試聴を閉じます。

フレーム解剖の **音声ビット解析・試聴 → コーデック比較…** からも開けます。この経路では解剖画面で読み込んだ記録全体を使います。録音先頭からの履歴を使い、確認済み制御フレームで初期化します。

キー変更・条件変更・中止時は古い結果と再生を破棄します。任意の実装のDLLが使えなくても、利用可能な独自実装などを選んで比較できます。受信サービスや通常再生のコーデック選択には影響しません。

## 対象

| 表示 | 実装 | 固定ソース |
| --- | --- | --- |
| 独自AMBE+2 (C・参照・軽量化) | 同梱 `vendor/ambe2` 参照C版。再生用の付帯処理を軽量化 | 従来PCMを保持。DLL・Python入力処理・テーブルのSHA-256を記録 |
| 独自AMBE+2 (Python参照) | 同じ仕様のPython参照版 | Pythonソース・テーブルのSHA-256を記録 |
| 独自AMBE+2 (変更前C版) | `vendor/ambe2_baseline` に保存した変更前ソース・DLL・ラッパー | `snapshot.json` に原版ハッシュを固定 |
| 独自AMBE+2 (位相再構成・補正OFF) | 同じ独自C復号器の合成位相だけを変更した別DLL | 補正OFFの比較用。追跡用ID `HR-EXPERIMENTAL-REGENERATED-PHASE-v1` を継続使用 |
| 独自AMBE+2 (参照C＋高域補正) | 参照合成に高域シェルフを追加 | `HR-HIGHBAND-SHELF-v1`、最大+2.5dB |
| 独自AMBE+2 (位相再構成＋高域補正・既定) | 位相合成に同じ高域シェルフを追加した通常再生の既定 | 位相プロファイルと高域シェルフのID・ゲインを別々に記録 |
| mbelib | [szechyjs/mbelib](https://github.com/szechyjs/mbelib) | `9a04ed5c78176a9965f3d43f7aa1b1f5330e771f` |
| mbelib-neo | [arancormonk/mbelib-neo](https://github.com/arancormonk/mbelib-neo) | `0a2335cf203fa1ff7229d26e2900613c7c1be45a`、2.5.0 |
| OpenDMR 復号部 | [MW0MWZ/OpenDMR](https://github.com/MW0MWZ/OpenDMR) 内のmbelib-neo派生復号部 | `d28164b39ba4d91ad5948ff22707937f8944f70f` |
| ambe2-c (blip25-vocoder C移植) | [tallcat4/ambe2-c](https://github.com/tallcat4/ambe2-c) の `decoder/`（MIT、AMBE-3000R互換・blip25-vocoderとビット一致）。共通INFO49・C0/C1品質を入力し、FEC訂正数をblip25の状態値に、訂正不能(e0=4)は欠落扱い（旧3600x2450経路と同じ対応） | `70e32cbfc1cf5a08f3e9a3fbe41f6a9873cc4ca6`。ソースは `vendor/codec_compare/sources/ambe2-c`、比較用DLLは `ambe2-c.dll` |
| ニューラルボコーダ (ambe_ai・GPU) | ambe_aiの学習済みGRU＋波形合成器 | 人声学習版の選択済みbase・envelope・voice。モデルと選択JSONのSHA-256を記録 |
| NCD-Stream (ニューラルコードブック・GPU/CPU) | ニューラルコードブック・ストリーム復号。CUDA対応GPUを優先し、使えなければCPUで逐次実行 | `tmp/receiver_quality_20261109/frozen_selection.json` の `codebook_voice`、voicing_scale=3。モデル・選択・実装のSHA-256と実際の機器を記録 |
| NCD-LUT v2 (学習コードブック・C/CPU) | 日本語重点版の学習済み倍音係数表・32成分の線形予測・C版の波形合成と入力検査。受信時ニューラル推論なし | `tmp/ncd_lut_japanese_final_v2_20261109/frozen_selection.json` の `scale1024_context50_cold0.npz` と `tmp/ncd_lut_cpu_packed_speed_20261109/ncd_lut_cpu.dll`。表・選択・推論条件・DLL・実装のSHA-256と実行Pythonを記録。既定はOFF（v3に置換） |
| NCD-LUT v3 (学習コードブック・全C/CPU) | v2と同じ学習表を使い、7バイト展開・入力検査・表参照・FP32予測・FFT雑音整形・調波発振の1フレーム全体をCで処理（ABI 2）。受信時ニューラル推論なし | 同じ選択JSON・学習表と `tmp/ncd_lut_v3_build_20261111/ncd_lut_cpu.dll`（SHA-256 `e409cce7f3be24c5049066f671b7028badfaadd43eac57a6ac2b75bdff6b7812`）。実行部は `research/table_free_decoder` の現行版。DLL・実行部のSHA-256とABIを記録 |
| ambe2-neurodec (ニューラル復号器・GPU/CPU) | [tallcat4/ambe2-neurodec](https://github.com/tallcat4/ambe2-neurodec) の `ambe49_causal_v1`（FocalNet＋iSTFTボコーダー、約340万パラメータ）。INFO49と参照復号器(ambe2-c)の出力のlog-melからクリーン音声のlog-melを予測して波形化 | コミット `f062aa698a9f78be1e24c207fd5b99461e00822c`。ソース・重み・ビルド済み参照復号DLLを `vendor/codec_compare/sources/ambe2-neurodec` に同梱。モデル・ソース・DLLのSHA-256と実際の機器を記録 |

NCD-LUT v2のDLLはABI 1で、現行の `ambe_ai` 実行部（ABI 2）では読めません。そのためv2は、DLLと一緒に保存された `tmp/ncd_lut_cpu_packed_speed_20261109/source_snapshot` の `native_codebook_runtime.py` で実行します。
NCD-LUT v3は `research/table_free_decoder` の現行実行部とv3 DLLで実行します。DLLは `NCD_LUT_V3_NATIVE_LIBRARY` で差し替えられます（v2用の `NCD_LUT_NATIVE_LIBRARY` とは別。ABIが異なるため）。ambe_aiの測定ではv2 NumPy版の約15倍・従来native版v2の約6倍の速度で、v2との差はPCM16最大1 LSBです。詳細は `ambe_ai/NCD_LUT_CPU.md` を参照してください。
NCD-LUT v2は `vocoders/ambe_ai`（開発用の別の場所は `AMBE_AI_ROOT`）にある日本語重点版の固定済み学習表とC版DLLを読み、CPUの `NativeARCodebookDecoder` で復号します。波形合成と入力検査はC、表参照・FP32予測・乱数・FFTは既存のNumPy実装を使います。
既定DLLのSHA-256は `ae48dd17754eb4690ff10849747c61c2c50956f56fc33553bca9f1ddabb0f641`。DLLがない場合や既定DLLのハッシュが違う場合は利用不可になります。ローカルで再ビルドしたDLLは `NCD_LUT_NATIVE_LIBRARY`（絶対パスまたは `ambe_ai` からの相対パス）で指定できます。
学習表のSHA-256は `104b6b0097917d3c2ba94867295bd7f4cfa7447d8cabe5e1dc6faccf7455c7df`。
有声度補正（global_scale=1024、context_strength=0.5）と音量補正−0.08629dBは表に反映済みで、実行時に重ねて適用しません。既知の無音後の開始表を使い、追加のcold-start表は使いません。
選択JSONと同じフォルダの `protocol.json` で受信時ニューラル推論・GPU・未来フレーム不使用を確認し、そのハッシュも記録します。従来のインライン推論条件を持つ独自構成も指定できます。表はコピーせず、固定済み選択とハッシュが一致しない場合は利用不可として表示します。
受信時にGRU・MLP・GPU・元codecの数値表を使わず、9フィールドの表参照・加算、線形予測、通常のDSPで8kHz・160標本/20msを生成します。NCD-Streamとは別方式です。
同梱Pythonを使う別プロセスで実行し、`DCR_NCD_LUT_PYTHON` でPython、`AMBE_AI_NCD_LUT_SELECTION` で固定済み構成を指定できます。他のニューラル方式の設定とは独立です。
共通INFO49・制御フレームでのリセット・音量一致試聴・匿名A/B・WAV／評価JSON保存の対象です。まとめ渡しでも1フレームずつ処理し、未来フレームを参照しません。
正常音声とzero-toneに対応し、一般トーン・消失・予約フレームは状態を進めず無音の `UNSUPPORTED` を返します。表読込・初回準備は速度計測から除外し、プロセス間通信は含めます。
元評価の位置合わせ補正は160標本＝20msで、総遅延の測定値ではありません。C版は同じ学習表を使い、NumPy版との差は元の96発話による検証でPCM16最大1 LSBです。詳細は `ambe_ai/NCD_LUT_CPU.md` を参照してください。
日本語開発群・既観測の回帰群で平均STOI/eSTOI等の選択条件を満たしましたが、冒頭の音量誤差・発話ごとの劣化・新話者・実機・聴取品質の課題は残っています。詳細は `ambe_ai/NCD_LUT_JAPANESE.md` を参照してください。

NCD-Streamは `vocoders/ambe_ai` からモデルと実装を読み込みます。開発用の参照先は `AMBE_AI_ROOT` で変更できます。
CUDA対応GPUとCUDA版PyTorchのあるPythonを検出した場合は `CudaGraphWaveformDecoder` を使用します。GPUは1フレームずつ処理するCUDA Graph版です。
GPUが使えない・起動に失敗した場合は、別プロセスのCPU NumPy・Numba版 `CompiledReceiver` を使います。CPU版の既定は同梱Pythonです。
GPU用Pythonは `DCR_NEURAL_PYTHON`、`ambe_ai/runtime.json`、Windowsのユーザー別Python配置などから探します。
`DCR_NCD_PYTHON` で実行Pythonを固定でき、`DCR_NCD_DEVICE=auto`（既定）・`cpu`・`cuda` で機器を指定できます。明示した `cuda` が使えない場合はエラーとして表示します。
結果一覧の `NCD-Stream (GPU)` / `(CPU)` と評価JSONで、実際の機器・バックエンド・Python・CPUへ切り替えた理由を確認できます。
別の選択済み構成は `AMBE_AI_NCD_SELECTION` で指定できます。GPU版の `AMBE_AI_SELECTION` とは別設定です。
入力は共通のINFO49、出力は8kHz・160標本/20msです。まとめ渡しでも1フレームずつ順番に復号し、未来フレームは参照しません。
トーン・消失・予約フレームは状態を進めず無音を返し、`UNSUPPORTED` として数えます。初回のモデル読込・JITコンパイルは比較時間から除外します。

配布版には mbelib-neo（`mbelib-neo.dll`・`libmbe-neo.dll`・そのソース）を同梱していません。mbelib-neo には再配布の許諾が確認できない ETSI EN 300 395-2 由来の TETRA 数値表が含まれ、ビルドから外す設定もないためです。比較画面では「利用不可」と表示されます。手元で使う場合は下記の再ビルド手順で作成してください。

追加DLLはWindows x64向けです。`vendor/codec_compare/manifest.json` にコミット・ビルド引数・バイナリのSHA-256、`sources/` に対応ソース・ライセンス・PFFFTソースを保存しています。開発環境のPATHに依存しないよう依存DLLも同梱しています。

OpenDMRは独立した別系統の復号アルゴリズムではなく、mbelib-neo由来の時点の異なる実装です。公開 `opendmr_decode` は固有FECを経由し品質カウンタをゼロにするため、この評価ではその下の復号APIに共通49bit・品質情報を渡しています。OpenDMRのエンコーダや公開72bit API全体の評価ではありません。[上流実装](https://github.com/MW0MWZ/OpenDMR/blob/d28164b39ba4d91ad5948ff22707937f8944f70f/opendmr.cpp)

## 比較条件

- 9byteの受信ブロックから、共通FECで49情報ビットを一度だけ取り出します。
- 秘話解除は既存のT49変換とPN196の物理ブロック位置を使います。選択したキーを全実装に同じように適用します。
- 各実装に同じ49bitとC0/C1の受信距離を渡します。旧mbelib型APIでは `errs=e0`、`errs2=e0+e1` に変換します。各実装固有の平滑化・補間・ミュート方針は保持します。
- 軟判定コード語は受信ビットとの整合を検査します。未記録・不適合時は硬判定に戻し、件数を記録します。
- 完全欠落・非音声割当て・割当不明・音声ビット未記録は、全実装から同じように除外します。欠落時の各実装のPLCは比較しません。出力の時間軸は除外区間を詰めたものです。
- raw経路では、付随eduのF=1件数がrawと一致したときだけ品質情報を適用します。不一致・eduなしの場合はrawの全4ブロックを音声として使い、その制限を表示・記録します。
- 合成結果・測定値・元のWAVは8kHz mono PCM16です。通常試聴と追加の音量一致版WAVには、「音量をそろえる」がONのときだけ固定倍率のRMS補正を適用します。

FECの訂正能力やビット配列変換まで含めた比較ではなく、共通パラメータに対する復号・合成経路の比較です。

## 指標と読み方

| 指標 | 意味 |
| --- | --- |
| ms / 20ms | 復号ループの経過時間÷入力ブロック数。反復測定の中央値 |
| RTF | 処理時間÷出力音声時間。1未満ならこの測定条件で実時間より速い |
| RMS dBFS | 復号直後PCMの平均的な振幅。0dBFSを上限とした参考値 |
| 飽和sample | PCM値が32767または−32768に達したサンプル数 |
| VOICE / REPEAT / MUTED等 | 各実装の出力処理回数。旧APIはエラー文字列と出力から分類 |

時間計測は共通FEC、最初の初期化・FFTのウォームアップ、制御フレームでの再初期化、WAV保存を除外します。Pythonからの呼び出し、PCMコピー、状態の判定・集計を含みます。CPU負荷・OSスケジューリングの影響を受ける参考値であり、受信システム全体のCPU使用率や30ch性能を表す値ではありません。

補間回数が少ない方式でも、誤った音声パラメータを通している可能性があります。RMSや波形の一致だけでは音質を評価できません。正解音声がない録音についてPESQ/STOIなどの客観的な品質点数は算出しません。同一区間を試聴して聞き取りやすさを比較してください。

## 保存内容

`comparison.json` はソース録音・eduのSHA-256、キー、FEC設定、除外件数、共通入力49bit・品質、状態初期化位置、各実装のバージョン・ハッシュ・測定値・処理種別・PCMハッシュを含みます。各 `*.wav` は同じ共通入力から生成した出力です。原録音は変更しません。

## コマンドライン

配布フォルダから実行します。`--edu` は対応する付随ファイル、`--soft` は軟判定の使用指定です。`--output` は未作成のフォルダを指定します。

```powershell
py -3.12 app/tools/compare_ambe_codecs.py recording.t98raw --edu recording.jsonl --key 0 --soft --repeats 3 --output diagnostics/my_comparison
```

`--codecs independent-c independent-python independent-baseline independent-phase independent-c-shelf independent-phase-shelf mbelib mbelib-neo opendmr` で全9経路を指定できます。既定では参照C・Python参照・参照C＋高域補正を除く6経路を評価します。高域補正だけを比べる場合は `--codecs independent-phase independent-phase-shelf` が使えます。

実録音2本の補正あり／なしのWAV、音量一致WAV、速度測定・ハッシュは [統合評価](../diagnostics/ambe_shelf_merge_20261017/REPORT.md) にあります。

軽量化と位相再構成版のソース・ビルド方法は [独自AMBE+2改善の開発ノート](vendor/AMBE_IMPROVEMENTS.md)、実録音の評価は [改善評価レポート](../diagnostics/ambe_improvement_20261017/REPORT.md) を参照してください。

再ビルド用スクリプトは `tools/build_codec_compare.py`、ブリッジソースは `tools/codec_compare_bridge.c` です。既定のソース配置はスクリプト冒頭を参照してください。GitHubからの取得は自動では行いません。MinGWの `gcc.exe` を `--cc` で指定できます。mbelib-neo本体の事前CMakeビルドが必要です。

## ambe2-neurodec

[tallcat4/ambe2-neurodec](https://github.com/tallcat4/ambe2-neurodec)（GPL-3.0-or-later）のAMBE+2 2450bpsニューラル復号器です。受信ビット（ambe_d順のINFO49）と、同梱の参照復号器（ambe2-c、blip25-vocoderのC移植）の出力から、クリーン音声を推定して8kHz・160標本/20msで出力します。
ソース・重み（`models/ambe49_causal_v1.pt`）・ビルド済みの参照復号DLL（`ambe2_neurodec/_lib/blip25.dll`）は `app/vendor/codec_compare/sources/ambe2-neurodec` に同梱しており、隣のプロジェクトは不要です。
同梱Pythonを使う別プロセスで実行し、CUDA対応GPUがあれば自動で使い、なければCPUで復号します（NCD-Streamと同じ `DCR_NCD_DEVICE`・`DCR_NCD_PYTHON` で指定）。
- 1フレーム(20ms)の先読みと約32msのiSTFT重ね合わせがあります。比較ではINFO49をまとめて渡すオフライン実行で、制御フレームでリセットした区間ごとに1回で復号します。区間の終わりは欠落フレームで補います。
- ボコーダー部の乱数はシード0で固定しており、同じ機器では同じPCMになります。
- 学習・評価はambe2-cのエンコーダーが作った音声フレームです。実機（AMBE-3000R）や実際の無線で受信したフレーム、トーン・DTMF・背景雑音フレームでの品質は未評価です。比較では全フレームを音声として渡します。
- 共通INFO49の処理ではFEC後のINFO49だけを渡し、ambe2-neurodec独自の欠落フレーム処理（欠落フラグ）は使いません（欠落は全方式で除外）。
- ライセンスは [LICENSE](vendor/codec_compare/sources/ambe2-neurodec/LICENSE)（GPL-3.0-or-later）、同梱の参照復号はMIT。学習データの扱いは上流の [README](vendor/codec_compare/sources/ambe2-neurodec/README.md) を参照してください。AMBE・AMBE+2はDVSIの商標で、DVSIとは関係ありません。
