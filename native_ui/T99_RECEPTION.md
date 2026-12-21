# STD-T99（コミュニティ無線）の受信と、プロファイルの受信方式

## 受信帯
`t99`（142/146MHz コミュニティ無線・18ch）を追加しました。
142.934375〜142.984375 MHz（CH1〜9）と146.934375〜146.984375 MHz（CH10〜18、CH18は呼出）を同時受信します。
HackRFなど8 MS/s以上の広帯域受信機が必要で、RTL-SDRは対応しません。
この帯域を選ぶと入力を最低8 MS/s、チャネライザーを1024分割（6.4 MHz）に設定し、18個の周波数だけを復調します。
中心144.959375 MHzは2群の間の空き帯域に置きます。ほかの帯域との切り替えは受信を再起動します。
分割版 `t99_142`（142MHz・9ch）と `t99_146`（146MHz・9ch）も従来どおり選べます。RTL-SDRでは分割版を使用してください。
3つの帯域はそれぞれ `[reception.t99]` / `[reception.t99_142]` / `[reception.t99_146]` で独立して設定できます。
RF部（6.25 kHz間隔・4値FSK・SW・PN9）はSTD-T98と同じなので、既存のRF・プロトコルサービスがそのまま受信します。

## C実装（`native_ui/src/t99_core.c`、`protocol_core` に含む）
フレーム解析（RICH／SACCH／FACCH／TCH）、通話の状態（発信者・宛先・名前・緊急・終話）、TCH72bit→48bit（Golay最尤復号）はCです。
SACCH/FACCHの復号は `protocol_core.c` のものを再利用します（T98と同じ符号）。Python版（`t99.py`・`tokuder_fec.py`）は参照実装で、
`tests/test_t99_native.py` が正常・誤り入り・乱数フレームで一致を確認します（フレーム解析＋通話状態は約30倍、TCHは約8倍高速）。
`tokuder_live` はC版があれば使い、無ければPython版に戻ります。

## TOKUDERの推論（`native_ui/src/tokuder_core.c`、`tokuder_core.dll`）
PyTorchなしで、モデル（tokuder48_causal_v1、約440万パラメータ）をCで実行します。
- 因果モデルなので、各層の直近6入力・励振の位相・iSTFTの重ね合わせを持ち越す**逐次処理**です（窓の再推論ではありません）。
  呼全体を一括復号した結果と、同じ雑音で**約61 dB一致**します（`tests/test_tokuder_native.py`、PyTorch基準との照合を含む）。
- 速度は1 RFフレーム（80 ms、4音声枠）あたり約5 ms（1スレッド、PyTorch版の窓再推論は約14 ms／2スレッド）。
- 励振の雑音はCの乱数（呼IDで種を固定）で、PyTorchの乱数とは別です。音は同等ですが、波形は一致しません。
- 重みは `app/tools/export_tokuder_weights.py` で `.pt` から `vocoders/tokuder/tokuder48_causal_v1.tkw`（約17.6 MB、gitには入れません）に書き出します。
  `TOKUDER_WEIGHTS` で場所を変えられます。DLLか重みが無ければPyTorch版（別プロセス）に戻り、`DCR_TOKUDER_NATIVE=0` でも戻せます。
- 残るPython: `tokuder_live` の入出力（ctypes）、受信方式の設定、オーディオサービスの分岐。

## 音声（TOKUDER）
RICH/SACCH/FACCH（宛先・発信者・名前・緊急・終話）の読み取りと、TCH72bit→48bitは上のC実装です。
`core/audio/tokuder_live.py` が呼ごとに `tokuder_worker.py`（PyTorch、別プロセス）へ送り、8 kHz PCMを受け取ります。
- 失われたRFフレーム・FACCH半区間は消失枠（直前の48bitを繰り返す）として20 msの時間軸を保ちます。
- 40フレームの履歴＋新フレームを推論し、後続フレームで変わりうる末尾480 sampleは保留します。励振位相は直前の再生サンプルに繋ぎ、雑音はRFフレーム単位の種で固定。呼全体を一括復号した結果と約42 dB一致（`tests/test_t99.py`、実機IQでは未評価）。
- デコーダー本体は `D:\ai\tokuder-neurodec`（GPL-3.0）。配布版は `vocoders/tokuder`（`tokuder_neurodec/` と `models/`）か `TOKUDER_ROOT` に置きます。**同梱処理は未実装**。
- 録音は `_tokuder` 付き、rawヘッダーbyte49=2、edu行に発信者・宛先・名前を残します。終話後に保留していた末尾は録音に入りません。

## プロファイルの `[reception]`
```toml
[reception]                 # 全帯域の既定
codec = "auto"              # auto / ambe2 / ralcwi / tokuder
modulation = "auto"         # auto / 4fsk / pi4qpsk

[reception.t99]         # 帯域ごと（帯域キー: 351, 467, t99_146, taxi450, ユーザー帯域 u1 …）
codec = "tokuder"
```
### 帯域ごとのオン／オフ（帯域の管理 → 「この帯域の受信方式」）
```toml
[reception.t99]
fsk = true          # 4値FSKの復調・通話の復号（既定: オン）。オフなら、この帯域のチャンネル処理を止める（--no-fsk）
dqpsk = true        # π/4 DQPSKを、この帯域の全チャンネルで監視する（既定: オフ。走査＝rf_backend.exe）
iq_channel = true   # DQPSKを確認したチャンネルのIQ（38.4 kHz）をセッションごとに保存（既定: オン）
iq_manual = true    # 広帯域IQの手動録音（受信信号の記録）をこの帯域で使える（既定: オン）
iq_trigger = true   # トリガー録音をこの帯域で使う（既定: オン）
```
4値FSK・DQPSK・チャネルIQは受信開始時に反映します。受信中に、これらが違う帯域へ切り替えるときは、受信を開き直します（ライブ切替はしません）。
手動録音とトリガー録音は、いまの帯域の設定をすぐ反映します。画面（帯域の管理）は、プロファイルを選んでいる間だけ編集できます。

優先順: 帯域別 → プロファイル既定 → 帯域の定義 → 周波数（T99の18chはTOKUDER）→ 自動（STD-T98: AMBE+2、極性反転でRALCWI）。
設定画面の「受信方式」タブで編集できます。コーデックは受信中も反映（`audio_settings.json` の `channel_codecs`）、変調方式は次の受信開始から。
**π/4シフトQPSKの復調は未実装**です。指定は保存・表示されますが、4値FSKとして受信します。

## 未検証
実機IQ、全18chの同時負荷、PyTorch無しの環境、音質の試聴。
