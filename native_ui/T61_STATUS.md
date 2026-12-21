# STD-T61（SCPC/FDMA、タクシー無線ほか）の受信: 分かっていること（2026-12-05）

## 変調
差動π/4シフトQPSK、4800 symbol/s、RRCロールオフ0.2（6.25 kHzチャネル）。
既存の「π/4-DQPSK データ受信」（`core/analysis/dqpsk_rtcm.py`）は同じ変調・記号レートで、同期語も一致します
（`0x1E56F` 20 bit、`0x2F94D06B` 32 bit のSB）。つまり既存のDQPSK受信はT61のレイヤ1にあたります。

## C実装済み
`native_ui/src/dqpsk_core.c`（`dqpsk_core.dll`）: バースト復調（ウェルチ→キャリアずれ→RRC→タイミング→差動復号）を、NumPy版と同じ計算で。
実記録（`data/dqpsk/*/channel.cf32` の全バースト）でビット・周波数・スコアが一致、合成信号（CFO±1500 Hz、SNR 20 dB）も復元（`tests/test_dqpsk_core.py`）。
`dqpsk_rtcm.demodulate` はC版があれば使います。

## まだ無いもの
- ビット列からの同期語検出・PN9・RTCMのCRC24・PICH（`decode_bits`）はPythonのまま。
- RFのCプログラム（`rf_backend.exe`）は `--dqpsk-rtcm` を除外しており、DQPSKはPythonバックエンド専用。チャネルIQの切り出しをCに入れる作業が要る。
- **T61の音声**: フレーム構成・誤り訂正・音声方式の根拠は、第三者の実装（github.com/symysak/arib `internal/std-t61`、MIT、作者自身が
  「実信号から推定した部分があり誤りがありうる」と明記）だけで、ARIBの原文は未入手（公式ページは403）。実信号での確認もまだ。
  - Aモード（付録1）のフレーム: 384 bit（192 symbol、40 ms）、同期語は[8,28)、RICH 52 bit（畳み込み、CRC4+CRC8）、TCH1 292 bit（PN9で撹拌、初期値は探索）。
  - 音声はAMBE+2 3600x2450（72 bit×4）またはAMBE+ 2000（40 bit×3）。前者は本アプリの既存AMBE+2系で復号できる見込み、後者は未対応。
  - 標準フレーム（18フレームのスーパーフレーム、RI/SW/FieldA/B、K=6の畳み込み 0o53/0o75、CRC16 など）の詳細は同実装の `l1`・`fec` にあるが未検証。
- 検証に使える実信号: 351 MHz帯のDQPSK記録のみ（RTCMデータ＝非音声）。タクシー帯（450/453/458/467 MHz）の音声IQは手元にない。
