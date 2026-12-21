<!-- Copyright (C) 2026 RALCWI test codec contributors
SPDX-License-Identifier: GPL-3.0-only
-->

# 出典と配布条件

このプロジェクトは、RALCWI 方式の音声を扱うための**試験用**コーデック（符号化器と試験合成）です。
RALCWI の仕様書・特許・文献は使っていません。根拠は、手元の ALINCO DJ-DP10 を使った測定だけです
（`D:\ai\rtlsdr\std_t98_decoder\dist_grport_win\STD-T98_grport_win\research\ralcwi`）。
本物の RALCWI の符号化・復号と同じ動作は保証しません。

## GPL-3.0-only の適用範囲

独自のコード・説明文は **GNU General Public License version 3 only（SPDX: `GPL-3.0-only`）** で提供します。
ライセンス全文は [LICENSE](LICENSE) に収録しています。著作権表示は
`Copyright (C) 2026 RALCWI test codec contributors` とします。
LICENSE 末尾の「or any later version」は例文で、このプロジェクトの許諾は version 3 only です。

## データ（`impl/ralcwi/ralcwi_v1.npz`）

研究側の `research/ralcwi/export_ralcwi_encoder_data.py` が作ります。中身はすべて自前の測定から得たものです。

- ビット配置（音程・音量・有声・音色の位置）と、受信パケットから求めた経験的な検査式
- 音色の表：HackRF → DJ-DP10 の閉じたベンチで 16,384 通りの符号語を送り、無線機のスピーカーの音を測ったもの
- 元にした本物のパケット（donor c18p1_2_Y）と、研究で電波に乗せたビットの書き換え 14 通り

出典ファイルと SHA-256 は npz の `provenance` に記録しています。
