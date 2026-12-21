# RALCWI外部復号器の実行部 v1

既存の3段研究パイプラインを、RAW/EDU録音と外部プロセスから呼べるようにした。**現在の②段は実機受信音で観測した音程14・17・18のみ。会話音声を復元する互換コーデックは未完成。** 音量、有声／無声、包絡は未確定のまま返す。

通常はパラメーターだけを取得する。`--pitch-preview` を指定した場合に限り、固定音量・有声・平坦包絡を仮定した**音程確認用の近似PCM**を出す。会話復号のM5は未達成。受信アプリには以下の明示的な音程確認モードを追加した。

## 受信アプリと録音ライブラリの音程確認

音声設定の「RALCWI音程確認（試験・会話の復号は未対応）」は既定OFF。ONにすると、研究用検査と公開通話の条件を満たした連続3パケット以降の観測済み音程だけを近似音で再生する。モデルは裏で読み込み、未準備や不成立の理由をチャンネル状態に表示する。AMBE復号器には渡さず、AI雑音除去で確認音が消されない別経路を使う。

録音ライブラリではRALCWIを選ぶと「音程確認（試験）」が表示される。クリック・ダブルクリック・Enterで、対応EDUとRAWを照合して近似音を作る。出力できる区間がなければ検査成立数と理由を表示し、無音を再生開始しない。処理は裏で行い、選択変更や停止後に古い結果を再生しない。モデルやEDUがない場合も理由を表示する。

表示はいずれも「会話復号未対応」。録音は元のRAW/EDUを保存し、近似音を通常の復号WAVとしてライブラリに追加しない。**この接続だけでDJ-DP10の会話が聞ける状態にはならない。** ①段の経験的検査がライブ記録でほぼ不成立になる問題と、②段の未確定パラメーターは残っている。

## 録音を処理する

配布フォルダーの [go_ralcwi_external_preview.bat](../../go_ralcwi_external_preview.bat) へRALCWIの `.t98raw` またはEDU `.jsonl` をドラッグすると、音程確認モードで処理する。音源の自動再生はしない。新しい出力先は `research/ralcwi/results/external_decoder_runs/` 以下。

RAWには対応するEDUが必要。標準の `std98_data/raw/<日付>/<名前>.t98raw` からは `std98_data/edu/<日付>/<名前>.jsonl` を自動で探す。標準外なら同じフォルダーの同名JSONLを探すか、CLIで `--edu` を指定する。EDUの全フレームに `frame_dw_hex` が必要で、RAWと36バイトのペイロードが全行一致することを確認する。

パラメーターのみ：

```powershell
.\python\python.exe research\ralcwi\ralcwi_external_decoder.py decode path\call_ralcwi.t98raw --out research\ralcwi\results\my_external_parameters
```

音程確認用の近似WAVも作る：

```powershell
.\python\python.exe research\ralcwi\ralcwi_external_decoder.py decode path\call_ralcwi.t98raw --pitch-preview --level-dbfs -30 --out research\ralcwi\results\my_external_preview
```

出力先は新規フォルダーとし、受信アプリのソースや録音ライブラリーの中へは出力しない。入力RAW/EDU、既存の音程表や録音は上書きしない。処理時間の上限は既定600秒、`--max-seconds` で最大3600秒まで指定できる。

| 出力 | 内容 |
| --- | --- |
| `packets.jsonl` | 各パケットの品質、通話状態、4つの20msパラメーター、欠落理由、PCMの時刻情報。未確定値はJSONの`null`。 |
| `run.json` | 入力・モデル・出力のハッシュ、成立数、近似PCMのフレーム数、仮定、能力情報。 |
| `APPROX_pitch_preview.wav` | 明示した音程確認モードで、実際に出力可能な区間がある場合だけ作成。mono・44.1kHz・16bit。 |

全区間が品質不良・未観測音程・未確定通話・秘話等の場合はWAVを公開せず、理由を`run.json`へ残す。パラメーターのみの実行もWAVを作らない。

EDUの`missed`で失われた80msパケット数を扱い、その時間を近似WAVでは無音で保持する。`seq`は全チャンネル共通なので時刻の復元には使わない。最初の記録パケットを時刻0とし、それ以前の`missed`は由来として保存するが録音の過去へ音を足さない。

## 外部プロセスとして使う

```powershell
.\python\python.exe research\ralcwi\ralcwi_external_decoder.py stdio
```

標準入力へUTF-8のJSONを1行ずつ送ると、標準出力へJSONを1行返す。`stdio --pitch-preview` で近似PCMを有効にする。モデルは起動時に1回読み、検査行列のハッシュが表と一致しない場合は起動を拒否する。標準出力に診断ログを混ぜない。

```json
{"op":"capabilities"}
{"op":"open","session_id":"ch42_call1"}
{"op":"packet","session_id":"ch42_call1","codec":"ralcwi","packet_index":0,"payload_hex":"8a0d62f3fcdabfffdc5fe65a64759750bb3ccf3809db83c83f9aa467e58943044b4bfb03","quality":{"crc_ok":true,"parity_ok":true,"mode":3,"sacch":{"MsgType":1,"CallStat":0}}}
{"op":"close","session_id":"ch42_call1"}
```

上の36バイトは実測の音程マーカーを使うAPI例。既定の3連続品質条件では、この1パケットだけからPCMは出ない。

| 操作 | 動作 |
| --- | --- |
| `capabilities` | `protocol=ralcwi-external-v1`、対応パケット、音程コード、各段の実装、モデルハッシュ、互換音声復号の未完成状態を返す。 |
| `open` | 通話状態が未確定の新しいセッションを作る。最大16。セッションIDは英数字・`_`・`-`の1～80文字。 |
| `packet` | 36バイトと明示した品質情報を解析し、4つのパラメーターを即時返す。 |
| `close` | 近似PCMの保留分を出力してセッションを破棄。ストリーム終端で必ず送る。 |
| `reset` | 保留PCMを捨て、時計・合成位相・品質連続数・通話状態を初期化。新しい通話へ以前の状態を継承しない。 |

入力1行は最大64KiB。重複JSONキー、非有限数、型違い、不正な長さ、時刻の逆行等は`ok:false`で拒否し、そのパケットによってセッションを進めない。EOFだけでは保留PCMを返さないため、正常終了時は`close`を使う。

## パケットと品質の契約

- `payload_hex`：**極性正規化・白色化解除後のTCH1+TCH2**、288ビット＝36バイト＝72桁hex。384ビット全フレームや、AMBEの49ビットパラメーターを渡さない。
- `packet_index`：通話内の80msパケット番号。整数で単調増加。飛んだ番号は欠落時間。セッションを新しい通話へ使い回す場合は先に`reset`する。
- `codec`：明示的に`ralcwi`。
- `quality.crc_ok`・`parity_ok`：必須の真偽値。未記入を良好とみなさない。
- `quality.mode`：RICHのM。初版はM=3の全音声パケットを対象とする。
- `quality.sacch.MsgType`・`CallStat`：必須の整数。通話識別は受信アプリの共有関数と`VOICE_CONTROL_MSG_TYPES = (0, 1)`を使う。MsgType 10等で再利用されるビットを通話状態へ上書きしない。
- `quality.control_bit_errors`：訂正数が分かる場合だけ指定。正の値を持つフレームは今回の外部実装では不採用。不明なEDUについては値を捏造せず`null`として結果に残す。
- `agreement`：別復調と全288ビットが一致したか分かる場合だけ指定。`false`なら不採用。未指定の場合は「一致確認なし」と明示する。

通話状態が分かるまではPCMをミュートする。信頼したMsgType 0または1のCallStat=0で公開通話と判断し、CallStat=1の秘話や未対応状態をミュートする。鍵復元は実装していない。RAWヘッダーの最終通話状態を使って、初期の未確定パケットを遡って公開扱いにしない。

①段は固定の経験的検査式による**検査のみ**。保護外96ビットの正しさや、メーカーFEC仕様の成立を証明しない。今回の入力には軟判定値がなく、ビットの自動修正は行わない。`frame_accepted`は入力品質とこのモデルの成立を示すもので、会話音声が復号できた意味ではない。

## 近似PCMの時刻と連続性

②段の`level_dbfs`、`voicing`、`envelope_db`は未確定のまま。音程確認モードの③段だけが有声・固定音量・平坦包絡を仮定し、その仮定をPCMのメタデータに入れる。未観測の音程を外挿しない。コード18の細部は未解明で、実機の保持試験で約120.57～121.06Hzの系列差が残ることも、完全な音程表が未完成である理由。

既定では品質に通るパケットを3件連続で確認してからPCMを出す。孤立した検査式成立だけで短い確認音が出ることを防ぐ。欠落・品質不良で連続数を戻す。`--min-good-packets`で1～25へ指定できる。パラメーターの観測自体はこの待ち時間で捨てず、`preview_quality_ready`と区別して返す。

80msにつきPCMは3528サンプル。1パケット先読みして終了フェードの要否を決めるため、`packet`応答の`audio`は通常**直前のパケット**に対応する。最初の応答では`audio=null`。`close`で最後を返す。

`audio.packet_index`・`audio.start_sample`で所属時刻を判断する。`start_sample=packet_index×3528`。IPC側は欠落分の巨大なゼロ列を返さないので、接続クライアントがその差分を無音で埋める。ファイル処理CLIはこれを実施する。

`audio.pcm`はlittle-endian signed 16bit mono PCMのbase64。連続した有効区間では基本位相をパケット境界でも保持する。20msや80msごとの音量正規化・周期的フェードを入れず、実際の開始・終了・無効区間だけでフェードする。振幅制限が起きた場合は`limited_samples`を報告する。

## 各段の交換

実装は `external_decoder/` 以下へ分離した。`ExternalDecoder(frame_decoder, parameter_decoder, renderer_factory=...)` の①・②は既存の`FrameDecoder`・`ParameterDecoder`契約を使う。現在の③は`StreamingPitchPreview`。各セッションで独立したインスタンスを作る。

ストリーム③段の交換実装は `factory(level_dbfs)`、`mask(ParameterBatch)`、`render(ParameterBatch, packet_index, next_contiguous_valid)` を提供する。`render`は3528サンプルのint16 PCMとメタデータを返す。未確定の有声／無声や包絡を正しく復元できた段階で、この実装を交換できる。

現在の`capabilities.compatible_speech_decoder`と`receiver_integration_enabled`は`false`。通常の互換音声復号器として自動選択できる能力はない。受信アプリの専用アダプターは上記の音程確認モードだけを明示的に接続する。

## 実データによる確認

24件を追加し、研究用テスト168件が成功。外部プロセスの実起動、MsgType 1、秘話・未確定通話、セッション分離、壊れた入力、未観測音程、保護ビット誤り、RAW/EDU不一致、欠落の無音、位相の連続性、最終PCMのflush、孤立パケットの抑止、各段の交換を検査した。

| 入力 | パケット | 検査・制御条件成立 | 近似PCMの20msフレーム |
| --- | ---: | ---: | ---: |
| 02:28 IQのオフライン抽出から作った検証用RAW/EDU | 303 | 292 | 938 |
| 本番で保存された同時刻のライブRAW/EDU | 299 | 1 | 0 |

検証用RAW/EDUは由来を別記し、本番の記録と混同しない。ライブ側の受信品質の課題を、この外部実装によって解決したとは扱わない。PCMを出せないライブ例では、無音のWAVを完成した録音として公開しなかった。

303パケットを1本の外部プロセスへ順次送った測定では、応答時間の中央値約1.55ms、95パーセンタイル約1.88ms、最大約2.60ms。起動約0.81秒。80msの入力間隔に対し今回の音程処理の計算には余裕があったが、完全な音声合成・受信処理を含む実時間保証ではない。ファイルCLIのPCMとIPCのPCMは303回のパケット出力すべてでバイト一致した。

[実装結果・近似WAV・監査](results/external_decoder_20261030/REPORT.md)を参照。元の受信アプリ・録音索引・モデル・WAVを保存し、無線機・SDR・スピーカーの操作は行っていない。
