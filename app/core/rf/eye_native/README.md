# C版アイパターン計算

`eye.c` は `core/rf/eye_pattern.py` の位相探索、シンボル抽出、レベル推定、
開口率・ばらつき・中心オフセット、補間と96×64の密度画像生成をCで行う。
集計は整数カウントの分布と明るさ変換表を使い、毎点の剰余・床関数呼び出しも減らした。
位相・中心・レベルの和にはペアワイズ加算を使い、画素境界での丸め差を抑える。

復調・復号に渡すサンプルは変更しない。既存の `chanbank.dll` と独立したDLLで、
FFTWやGNU Radioを必要とせず、呼出しごとに作業領域を分離する。
Python側は `ctypes.CDLL` で呼び、C計算中はGILを解放する。
受信側の画像更新間隔・一度に処理する枚数、ステータス形式、Qt描画は従来どおり。

DLLが存在しABI・計算条件が合う場合に自動使用する。
DLLが無い場合や条件が違う場合はPythonへ戻る。
比較用の環境変数 `STD_T98_EYE_BACKEND=python` でPython版を指定できる。
実行中の受信プロセスにはコード変更が反映されないので、受信を停止して再開する。
本体の再起動でも反映する。

## ビルド・検証

appフォルダで `python tools/build_eye.py` を実行する。
必要なら `--cc <gccのパス>` を指定する。同梱MinGWまたはradiocondaのGCCも検出する。
`eye_pattern.build.json` にコマンド・コンパイラ・CソースとDLLのSHA-256を記録する。
既存の復調DLLは再ビルドしない。Windowsの配布DLLはx64。

`python tools/benchmark_eye.py --output <新しいJSONファイル>` で模擬波形を比較・計測する。
36条件をC/Pythonの順番を交互にして各12回測定する。SDRや音声デバイスは開かない。
同梱Python 3.12.9 / NumPy 2.2.3での結果は、中央値5.05885ms → 0.538ms（約9.4倍）。
この36条件では全画素・全指標が一致した。これは画像計算の測定値で、
RF受信全体の速度・取りこぼしへの効果は実受信で未測定。

関連テストは `tests/test_eye_native.py`、既存の表示・制御・チャネル処理は
`tests/test_eye_pattern.py`、`tests/test_c_chanbank_backend.py`、`tests/test_dqpsk_native.py`。
同梱環境では75件通過。診断有効時は処理状況の内訳に `eye_pattern` の時間も記録する。
