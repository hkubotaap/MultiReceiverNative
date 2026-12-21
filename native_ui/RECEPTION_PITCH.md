# 受信統計とピッチ周期探索

UI・設定・再生条件を変更せず、受信カウンターと窓、周期候補の相関探索をCへ接続する。

| ファイル | 担当 |
| --- | --- |
| `src/reception_stats.h/.c` | 受信・欠落・不明・音声・FECのカウンターと100ブロックのリング |
| `src/listening_dsp.c` の `pitch_estimate` | 20〜140サンプルの相関探索、厳密な最大値比較 |
| `../app/core/audio/reception_native.py` | ABIサイズ検査、C状態・品質率の受取 |
| `../app/core/audio/reception_quality.py` | 時刻・CSM・公開辞書、互換用の可変窓 |
| `../app/core/audio/listening_dsp.py` の `_numpy_dot` | 使用中NumPyのBLASと整数ABIの選択・保持 |
| `../app/core/audio/plc.py` | 周期探索の呼出し、履歴と復帰処理 |

受信統計は従来どおり80 ms単位の受信・欠落数と、20 ms単位の品質窓を区別する。欠落数不明、パリティ不明、モード不明、FEC不明、非音声を別に扱い、初回受信前の欠落は通話途中の損失として数えない。全体窓は100ブロック、短い判定窓は直近25ブロックで最低10ブロックが必要。不明値が窓にあれば品質率はNone。

`ReceptionState` は呼出し側の176バイトの構造体。Cのサイズを確認してから使う。状態をローカルへコピーして計算し、正常時だけコミットするため、64ビットの桁あふれや入力不正で途中のカウンターを残さない。巨大な整数は従来のPython任意長整数処理へ戻る。

既存の `counts` はdict互換で、スナップショットのキーと型を維持する。直接編集・辞書置換は検出し、そのインスタンスを互換経路へ戻す。可変dequeの `window` / `short_window` を外部へ渡すときも、現在値を展開して互換経路へ戻し、取得した窓への変更を失わない。通常の再生と状態公開ではCの窓を使い続ける。時刻・セッションID・CSM・公開用辞書の変換はPythonが担当する。

周期推定は、NumPyが使用しているネイティブCBLASのddotをCから借りて呼ぶ。同梱環境は `libblas.dll` の32ビット整数ABI（MKL）、検証した開発環境はNumPy付属OpenBLASの64ビット整数ABI。関数とDLLを保持し、C内で候補の相互相関・自己相関・正規化・最大値比較を回す。PythonへのコールバックやBLAS設定の変更は行わない。同じBLASの加算を使うため、候補がほぼ同点の周期音も従来の選択を保つ。

対応が確認できないBLAS、非連続・非整列入力、旧DLLは既存の推定へ戻る。`estimate_pitch(native=False)` と `ReceptionQuality(native=False)` は比較用で、画面の設定は増やしていない。

`app/tests/test_reception_pitch_native.py` は310履歴の周期選択、借用ddotの数値、1500パケットの全カウンター・窓・品質率・公開情報、可変API、桁あふれの非コミット、ギャップからの復帰を比較する。

`app/tools/benchmark_reception_pitch.py --output-dir 新しいtmpフォルダー` はpytestなしでも実行できる。309履歴・2000パケットを比較し、周期探索100回と統計更新1000回（短い窓を毎回、全体窓を5回に1回取得）を交代測定する。NumPy版・BLASの整数ABIとDLLハッシュ、各試行、中央値を保存する。比較先は現在残しているPython互換経路。復号・パケット制御・UI・デバイス出力は含めない。
