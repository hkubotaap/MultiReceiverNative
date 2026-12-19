# MultiReceiverNative

Windows x64向けの配布専用リポジトリです。開発用ソースは含みません。

## ダウンロード

[最新の配布版](https://github.com/hkubotaap/MultiReceiverNative/releases/latest)

ZIPを展開し、MultiReceiverNative/DCR_Receiver.bat を実行してください。
初期設定はRTL-SDRです。HackRFは画面でプロファイルを切り替えてください。

## 同梱内容

- ネイティブ受信画面・記録確認ツール・RF配信・無線機接続
- 既定のAMBE+2再生エンジン
- 必要な実行時DLL、実行用画面資産、ライセンス文書

RALCWIボコーダー、追加AMBE+2エンジン、Python本体、研究用・AI音声強調モデルは同梱しません。
個人設定、受信・録音データ、実行中の管理ファイルも含みません。
python フォルダーには実行時DLLだけを配置しています。

Windows標準の日本語フォントと、SDRに対応したUSBドライバーが必要です。
ライセンス文書はZIP内の licenses を参照してください。

各Releaseの .sha256 ファイルと、展開後の manifest.json でファイルを照合できます。
