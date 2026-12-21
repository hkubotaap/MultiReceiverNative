# 逐次再生のPCM・秘話パケットspool

`src/replay_spool.c` が既存のPython TemporaryFileのWindowsハンドルを複製し、4-byte little-endian長さ+データの追記・peek・commit・読み出し位置・未消費量を管理する。ファイルの場所とdelete-on-close寿命は変更しない。C所有の複製ハンドルを先に閉じ、元の一時ファイルは既存のcloseで閉じる。アプリのロックは維持する。

PCMは読み出してpending bytesが0になった際に、従来と同じくファイルを0バイトへ戻す。末尾に残るゼロ長レコードも同じ扱い。秘話パケットは従来どおり消費済み部分を終話まで保持し、読み出し位置だけを進める。秘話のkey待ち、遅れて判明したkey、再生順、オプションと通話識別を変更しない。

peekは読み出し位置を変更せず、VoiceBurstPacket.decodeが成功してからcommitする。形式不正なら同じレコードを再度読める。書込失敗時は旧終端へ戻し、復元できなければそのspoolをエラー状態とする。途中まで成功したC IOを参照処理へ再試行しない。整数/長さ/ファイル範囲を検査し、無効commitや不正レコードでは進めない。

旧DLL・複製不可・空でない初期ファイルでは従来のPython IOを使う。PCMの通常bytes/bytearray以外の入力ではC複製を閉じて同じファイルのPython IOへ戻し、書込み済みデータと読み出し位置を維持する。bytearrayは不変コピーにしてからCへ渡し、コピー後の長さを使う。

2026-12-03検証: 4000回のPCM追加/取出し/準備判定でPCM・pending・queued・読み出し位置・ファイル長が参照実装と一致。200秘話パケットでkey待ち・終話・key設定後のpacket/key/optionsと読み出し状態が一致。バイト単位の保存形式、peek繰返し、無効commit、パケットdecode失敗時の非消費、read-only IO、可変/特殊入力フォールバックも確認。同梱Pythonでも通常終了。C単体では元ハンドルclose後の複製寿命、切詰め、破損ファイルでの非消費を確認。関連pytest37件成功、CTest9件成功。

同梱Pythonで80ms PCMのappend/take/empty resetを1000回、交互順・ウォームアップ後8試行で比較。中央値は従来102.738ms、C版102.995ms、1往復約0.103ms。デコーダ・混合・デバイス出力は含まない。結果は `D:/ai/ambe_ai/tmp/replay_spool_native_20261203_v1/benchmark.json`。

UI変更・受信停止なし。listening_dsp_fede1fa01642f11d.dllを配置し、次回プロセス起動時に適用する。逐次通話オブジェクトの状態、packet encode/decode、準備/推論、録音ファイルの書込・終話確定・索引などにはまだPythonが残る。次は録音管理を移す。
