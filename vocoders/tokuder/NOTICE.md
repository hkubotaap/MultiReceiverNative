# TOKUDER（STD-T99）デコーダー

`tokuder48_causal_v1.tkw` は、tokuder-neurodec（https://github.com/tallcat4/tokuder-neurodec、GPL-3.0-or-later）の
学習済みモデル `models/tokuder48_causal_v1.pt` の重みを、`app/tools/export_tokuder_weights.py` で書き出したものです
（`native_ui/src/tokuder_core.c` が読みます）。`tokuder48_causal_v1.json` は元のモデルの構成と評価値、`LICENSE` は元のライセンスです。

- 元のコードと重みはGPL-3.0-or-laterです。Cで実装し直した `tokuder_core.c` も、これに従います。
- 学習データにはJVS・JSUTを含みます（元のREADMEの注記を参照）。再配布の可否は利用者が確認してください。
- 重みを書き出し直すには、PyTorchのあるPythonで `app/tools/export_tokuder_weights.py` を実行します。

## 学習データと重みについて（上流 tokuder-neurodec の注記）

- 学習データの一部には、配布元の利用規約があります。JVS は非商用・研究目的の利用に限られ（再配布不可）、JSUT にも配布元の利用規約があります（ほか、VCTK は CC BY 4.0）。
- 上流は、日本の著作権法第 30 条の 4 第 2 号（情報解析のための利用）により、これらのコーパスをこのモデルの学習に用いることは許されると考え、また、学習済みの重みは各コーパスの音声を含まず復元もしないため、
  重みの配布はコーパスの再配布には当たらないと考えています（法的な判断を断言するものではない、と上流も書いています）。
- コーパスの利用規約の解釈や、日本国外での扱いについては、利用者自身で確認してください。本プロジェクトは、上流と同じ立場で重みを再配布しており、独自の判断を加えていません。
- 「TOKUDER」はアイコム株式会社の登録商標です。本プロジェクトは同社とは関係がなく、同社の承認・関与を受けたものではありません。名称は、ARIB STD-T99 の音声フレームとの互換性を示す目的でのみ使用しています。
