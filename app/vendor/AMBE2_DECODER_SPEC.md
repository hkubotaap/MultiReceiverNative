<!-- Copyright (C) 2026 AMBE+2 PC reference codec contributors
Original explanatory text: GPL-3.0-only.
TIA-derived numerical appendices: redistribution terms unverified; see NOTICE.md.
-->

# AMBE+2 デコーダ技術仕様調査

版: 0.13 / 調査日: 2026-10-06 / 言語: 日本語 / 状態: **固定対象の全event PC参照動作を定義。参照選択は明記し、公式内部動作・製品互換性・独立実装検証は未確認**。

本書は公開一次資料から復号処理を再構成した調査結果である。対象は **TIA Half-Rate、3600/2450 bps、72/49 bit、20 ms**。本書では2014年版S01に加え、公式公開の2009年附属規格S28と、それが合成処理を参照する2003年親規格S29を照合した。復元プロファイルIDは `TIA-HR-2009-RECONSTRUCTED-v0.13`。これは本書の資料統合IDで、TIAによる認証・2014年版の公式訂正という意味ではない。DCRの特定機種・ARIB STD-T98の特定方式との同一性は UNKNOWN。

2014年版の印刷疑義のうちinterleave、PRBA総和、無声音bin区間/IDFT、有声音二次位相は旧公式規格で定義を確認できた。pitch単位とHOC配置は明記した一次定義からの数学的導出を採用し、信頼度はINFERREDのまま保持する。版0.3の低誤り率訂正経路、版0.4の全hard FEC報告、版0.5の全V高誤り率経路を引き継ぐ。版0.6は閾値候補の全分岐で結果が一致する条件から、無声音を含む履歴追跡経路とtone構文/保護bitの契約を追加した。版0.7は公開host仕様とerrataから独立測定のpacket境界/設定順/事象分離を具体化した。版0.8は別版の公式定義/具体例からhost SAMPLES03/channel0 no dataを補強し、製品間の制御差を固定した。版0.9はtone分類の誤った説明を訂正し、marker優先規則を統一した。tone構文/分類とPCM/stateを分離し、制限付きPCM経路は§12.1..12.4のままとする。混在V/UV帯域、一般特殊フレーム、DCRへの適用は未確定である。

版0.12の追加参照profile `HR-PUBLIC-E4ZERO-v1` / §12.6では正常VOICE/SILENCEの全valid qualityと初回T5まで規則を固定した。ε4役0/τ初期20480はS49に基づくTHIRD_PARTY_ONLY / SPEC_DECISION。全特殊stateと独立PCM適合は未完成。

追加参照profileは `HR-PUBLIC-500HZ-v1` / `M500-CENTER-v1`。公開nominal500Hz geometryを明示採用して通常VOICE全b1を展開するINFERRED profileで、§6.4/12.5に受理/状態更新を固定する。公式TIAの欠落式を訂正したとの主張ではない。調査停滞の原因と完了条件の修正は§14.1。

関連文書: `SOURCES.md`（資料IDとURL）、`TRACEABILITY.md`（DEC番号）、`UNRESOLVED.md`（U番号）、`TEST_PLAN.md`、`CLAUDE_CODE_IMPLEMENTATION_GUIDE.md`。プログラム実装は今回の成果物に含まない。

版0.11ではユーザー提供のS48対データを実読した。72bitは本書DIBIT36で展開でき、49bitには§2.1の転置が必要である。転置後は全360frameで本書のhard FEC候補と一致した。基準音声の生成元はREADMEによるとmbelibであり、正規DVSI機器の音声ではない。先頭352frameの第三者比較と、末尾8frameの品質報告差を分離した。詳細はTEST_PLAN §7.8。これにより入力adapterの不足は対象データについて解消したが、全core/公式PCM適合を解決したものではない。

版0.13の全経路PC参照profileは **HR-PUBLIC-ALLFRAMES-v1 / §12.7/12.8**。通常音声・無音・反復・ミュート・明示欠落・tone・復帰を定義した。未記載自由度の出典/設計選択と、正式標準のUNKNOWNを区別する。既存限定profileも比較用に維持する。

## 1. 根拠と対象プロファイル

**今回の対象契約** (2026-10-06ユーザー指定、DEC-128): AMBE+2 **3600×2450、FEC付き72bit／FEC除去後49bit、20ms/frame、8000Hz mono PCM、160sample/frame**。PC referenceのPCM16保存は§9.4。72bitはCODE72/DIBIT36を明示し、49bitはINFO49または明示adapter付き外部配置を指定する。同じbit数だけで同じ配置と見なさない。一般AMBE製品群、48bit方式、RF/T98 transport全体、ESP32性能の完成をこのcodec契約へ含めない。

CONFIRMED = 一次資料に明記。CORROBORATED = 複数一次資料が同じ技術事項を支持。THIRD_PARTY_ONLY = 第三者資料だけ。INFERRED = 数学的導出または解釈。UNKNOWN = 不足。UNVERIFIEDは検証状態を表し、信頼度の代用ではない。**原文がCONFIRMEDでも、その記述の正しさ・DCRへの適用は別問題**である。SPEC_DECISIONは本調査の入出力契約であり、標準の事実とは扱わない。

主資料 S01 は [TIA公式公開ページ](https://connect.tiaonline.org/viewdocument/tia-102baba-a-vocoder-descriptio)の162ページPDF。以下の「p.」は印刷ページで、数式・附属書のPDFページは印刷ページ+14。例: p.127=PDF141ページ。S02は [US8359197B2 公報](https://patents.google.com/patent/US8359197B2/en)。S02の表をS01の表に無断で置換しない。

S28/S29は別の[TIA公式公開ページ](https://connect.tiaonline.org/viewdocument/tia-102baba-vocoder-description)の添付。S28=`TIA-102.BABA-1` (2009年7月、内部版1.0.6)、56 PDFページ、印刷page+11。S29=`TIA-102.BABA` (2003年12月、本文Version1.4)、138 PDFページ、印刷page+16。S28 §3/§4.4はS29 Chapter11をHalf-Rate合成の参照先として指定しており、別方式の合成を任意に流用したものではない。

| 名称 | 本書での扱い | 根拠・信頼度 |
|---|---|---|
| AMBE | 旧世代。AMBEの正式名称中のAdvancedを後発製品と混同しない | S03/S04、CONFIRMED |
| AMBE+ | 別世代。D-STAR互換モードを本書に流用しない | S03 Table 120、CONFIRMED |
| AMBE+2 | 複数の音声/FECレートを持つ製品群 | S03 Table 119/120、CONFIRMED |
| 3600x2400 | 通例の表記を total/speech の意味で読む場合、20 msなら72/48 bit。名称だけではコードブックもFECも特定できない | bps×秒の算術 INFERRED、アルゴリズム UNKNOWN |
| 3600x2450 | 本書のS01 Half-Rate。72=49+23 bit。DVSIマニュアルのP25 Half-Rate対応と整合 | S01 §13、S03 rate 33/互換表、CORROBORATED |
| AMBE+2 Advanced | 曖昧な呼称。公式の現行表記 AMBE+2-AdV とは区別して確認する | S04、CONFIRMED/名称対応 UNKNOWN |
| AMBE+2-AdV | 追加のFEC・エラー緩和等を持つ後発製品。旧方式との互換性という宣伝は、内部処理の同一性の証明にならない | S04、CONFIRMED。対象外 |
| DCR | ARIB STD-T98の方式/部・局種/機種/改訂版を固定する必要がある | S05/S06/S07/S08、採用例 CONFIRMED、3600/2450との同一性 UNKNOWN |

ARIB公式概要はT98 2.0 (2023-10-04)。公開サンプルは目次等で、音声符号化章の全文ではない。CMLのT98/T102対応資料にはAMBE+2 EHRと他のボコーダの選択肢があり、AOR製品資料にはDigital CRのAMBE+2対応がある。これらはすべてのDCRのレート・量子化表・ビット順を確定しない。[ARIB概要](https://www.arib.or.jp/kikaku/kikaku_tushin/desc/std-t98.html)、[CML資料](https://cmlmicro.com/Content/Downloads/CMX7241_7341_FI-3_ds.pdf)、[AOR資料](https://www.aor.co.jp/wp/wp-content/uploads/2017/07/AR-DV1_JP.pdf)。DEC-001〜006、U-001。

## 2. 境界、入力形式、bit番号

S01 §13,14 (CONFIRMED): mono、8 kHz、20 msごとに160 sample。音声情報2450 bps=49 bit/frame、FEC 1150 bps=23 bit/frame、codec総量3600 bps=72 bit/frame。無線の同期・制御・外部スクランブル・暗号・RF変調を含めた回線速度とは異なる。72 bit中に追加のcodec CRCを置く規定はこのHalf-Rate部分にない。FECのparityは§4に含む。

実装境界を3種定義する (SPEC_DECISION、DEC-007)。バッファ長だけで形式を自動推定してはならない。

| format | 内容 | 長さ | 確定できる範囲 |
|---|---|---|---|
| INFO49 | 復号済み u0,u1,u2,u3 のMSB順連結 p[0..48] | 49 bit、packed時7 byte | parameter unpackまで確定。通信路誤り情報は別入力 |
| CODE72 | 変調済み c0,c1,c2,c3 のMSB順連結 | 24+23+11+14=72 bit、9 byte | FECを独立に検証するための内部契約。無線上の順序ではない |
| DIBIT36 | S28 Annex Hのsymbol順、各symbolのBit1,Bit0順 | 36 dibit、72 bit | 全72 bitのpermutation確認済み。S48の抽出済み72bitで照合、一般DCRの無線順はUNKNOWN |

配列p、qは0始まり。整数b_i、u_i、c_iの括弧内番号は0=LSB、width−1=MSB。`b_i = Σ bit(b_i,r)·2^r`。packed形式は最初のbitをbyte0 bit7に格納し、次をbit6に格納する。INFO49の最終byteの未使用下位7 bitは0とする。PCM16ファイル契約はsigned little-endian、8 kHz、mono (SPEC_DECISION)。標準はホストbyte orderを指定するものではない。

外部スクランブル/暗号解除、TCH抽出、RF dibit極性、DCR interleaveの追加層は UNKNOWN。本書のdata-dependent bit modulationをRF scramblingや暗号と同一視しない。INFO49入力ではFEC/bit modulationをもう一度実施しない。INFO49には上流のε0/ε1とfailure判定、または呼出側による明示的なerror-free宣言を添える (SPEC_DECISION)。宣言がある場合だけε0=ε1=0として扱う。情報bitだけから通信路qualityを推定しない。

### 2.1 ユーザー提供データ専用adapter（DEC-120）

対象capture IDは `DATASET-T98-S48-v1` (S48)。同captureの `ambe3600x2450_72bit.bin` は9byte/frame、MSB firstで**DIBIT36**として展開する。ファイル名の72bitからCODE72と推定しない。S28 interleave/Golay/PNで先頭352frameの両保護語は無訂正コード語となり、後述の49bit変換と全360frameで候補情報語が一致した (OBSERVED、対象capture限定)。RF→TCH抽出全体や他のDCR機種の標準性を認証する結果ではない。

同captureの `ambe2450_49bit_thumbdv.bin` は7byte/frame、MSB first、末尾7bit=0だが、本書INFO49とはbit順が異なる。adapter ID **`DATASET-T49-COL18-v1`** を明示して、入力t[0..48]からINFO49のp[0..48]を作る。

`p[Q[j]]=t[j]`、j=0..48。転置Qの完全定義:

- j=0..38: `Q[j]=(j div 3)+18*(j mod 3)`。
- j=39..48: `Q[j]=13+((j−39) div 2)+18*((j−39) mod 2)`。

同値のQ配列（読み順tの各bitが入るp位置）:

```text
0,18,36, 1,19,37, 2,20,38, 3,21,39, 4,22,40,
5,23,41, 6,24,42, 7,25,43, 8,26,44, 9,27,45,
10,28,46, 11,29,47, 12,30,48,
13,31, 14,32, 15,33, 16,34, 17,35
```

Qは0..48の各位置を1回だけ持つ。本書INFO49を18bit/18bit/13bitの3行へ分け、列ごとに上から読み出すと入力tとなる。規格由来のhard FECで得たpと、添付tの先頭128frameのbit-columnを比較して49位置すべて一意に同定し、固定Qのまま未使用224 clean frameで確認した。さらに末尾8frameも本書hard FECの**候補**pと一致する。無効品質の候補を有効語に昇格させない。ThumbDVというファイル名だけから、DVSIの全host/rateへこの配置を適用しない。

capture先頭のfixture:

| 外部DIBIT36 / 9byte | 外部T49 / 7byte | 本書INFO49 / 7byte | 本書CODE72 / 9byte |
|---|---|---|---|
| 95 4b e6 50 03 10 b0 07 77 | cd 4a c3 01 b6 e6 00 | 98 02 b9 4f a4 d3 80 | 98 08 1b 80 71 c4 9f 49 a7 |

u=[2432,697,637,2471]、b=[76,16,0,87,77,8,14,13,7]、両protected距離0。外部T49をINFO49へそのまま渡すとこのfield値にならない。逆変換は `t[j]=p[Q[j]]`。品質情報は別に渡し、T49/INFO49への変換で捨てない。OBSERVED adapterは本書の標準INFO49/CODE72/DIBIT36契約を変更しない。

## 3. 全information bitと量子化index

音声/無音のfieldはすべてunsigned自然2進整数 (S01 Table 12〜18、S02 Table 6、CORROBORATED、DEC-008〜010)。符号付きなのは表の実数値であり、index自体ではない。

| index | width | 範囲 | 変換・用途 | reserved/error |
|---|---:|---:|---|---|
| b0 | 7 | 0..127 | 非toneのpitch + frame type | marker非該当時120..123 erasure、124..125 silence、126..127予約tone域。toneは§3.1の専用判定を先に行う |
| b1 | 5 | 0..31 | VUV[b1][0..7] | encoderはvoiceで0..16を探索。17..31も受信表は全UV |
| b2 | 5 | 0..31 | Δγ=GAIN[b2] | 全範囲に表あり |
| b3 | 9 | 0..511 | G2..4=PRBA24[b3] | 全範囲に表あり |
| b4 | 7 | 0..127 | G5..8=PRBA58[b4] | 全範囲に表あり |
| b5 | 5 | 0..31 | block1 HOC、4要素 | 全範囲に表あり |
| b6 | 4 | 0..15 | block2 HOC、4要素 | 全範囲に表あり |
| b7 | 4 | 0..15 | block3 HOC、4要素 | 全範囲に表あり |
| b8 | 3 | 0..7 | block4 HOC、4要素 | 全範囲に表あり |

p = u0(11..0) || u1(11..0) || u2(10..0) || u3(13..0)。本書附録Aに **49 bit全行** の対応を収録する。pとb_iのフィールド連結順は違う。sum(width)=49。一つのb_i bitが複数pに出ることも、未配置bitもない。

frame typeは§3.1の順序で先に判定する。toneはu0(11..6)=63で検出して§11の専用formatを使う。voice/silenceのb0..b8としてtoneを解釈しない。erasure時は他fieldを使わない。silenceはPCMゼロを意味せず、スペクトルが符号化された無声音である。

### 3.1 tone専用配置を優先する分類契約

S01 §16冒頭 p.73/PDF87、S28 §7 p.19/PDF30は、u0の先頭6bitが63ならtoneとし、その場合voice/silence用のbit表を無視すると明記する (DEC-106、CONFIRMED)。以下はtrusted information wordsへのstateless分類で、FEC検出failure/quality-invalidの候補を有効frameへ昇格させない。INFO49は§2の上流quality宣言を必要とする。

| 順序 | 条件 | 構造上の結果 / 次の処理 |
|---|---|---|
| 1 | FEC failureまたはquality-invalid | INVALID_QUALITY。candidate markerは診断のみ、tone/voiceの有効復号に使わない |
| 2 | `(u0>>6)==63` | TONE_MARKER。§11のAD/ID/paddingを読む。通常のb0/type判定を実行しない |
| 3 | marker非該当、voice配置のb0=0..119 | VOICE。b1..8を通常展開 |
| 4 | marker非該当、b0=120..123 | ERASURE。残りのvoice fieldを使わない |
| 5 | marker非該当、b0=124..125 | SILENCE。通常fieldからspectrumを復元しv=全UV |
| 6 | marker非該当、b0=126..127 | INVALID_TONE_MARKER。本書の厳密referenceで不完全tone構文とする (SPEC_DECISION)。成功PCMを返さず、PLCはU-012に従う |

marker判定自体は有効toneの周波数/振幅/状態まで保証しない。invalid IDはtone専用規定でerasure、copy不一致はU-013、padding不正は本書のINVALID_PADDINGとなる。正常voiceにはu0上位4bit=15が生じないため、このmarker分岐でb0≤119のvoiceをtoneへ奪うことはない。FECの誤訂正や無保護bitの正しさをこの分類が証明するものでもない。

通常voice表を**誤って**toneへ適用した診断値を `b0_voice_layout=((u0>>8)<<3)|((u3>>9)&7)` と呼ぶ。tone Table20でu3(12..5)はID4なので、一致copyの場合は **`b0_voice_layout=120+((ID>>4)&7)`** となり、120..127のどれでも生じる (DEC-107、FORMULA_DERIVED)。これはtoneにpitch量子化indexが存在するという意味ではない。ID5は120、ID64は124、DTMF ID128は120、ID255は127。従って先にb0=120..123をerasure、124..125をsilenceと扱う実装は、正しいtoneを別経路へ流してしまう。

S01 §16冒頭の「marker判定とb0=126/127判定が等価」という文章は、同節が禁じるvoice配置による展開を行うと成立しない。§16.2 p.74は120..127と明記し、専用Table20も上の導出に一致する。版0.8以前の本書§11が「6 MSB=63から126..127になる」と説明したのは誤りであり、版0.9で撤回した。本書は明示marker/専用配置を採用し、原文の等価性記述との不整合は出典監査に残す。公式errataの発見という意味ではない。

## 4. FEC、parity、bit modulation、interleave

### 4.1 Golay

S01 §14.2 Eq189〜192 (CONFIRMED、DEC-011〜014)。GF(2)の行ベクトル乗算:

`c0 = u0·G24`、`c1 = (u1·G23) XOR mask(u0)`、`c2=u2`、`c3=u3`。

G23は附録Bの12行23列。G24は各G23行の右端に、その行の23 bitのXORを付けた12行24列。したがってc0(0)が追加のeven parity。左mostはMSBで、行0はu(11)、行11はu(0)。生成多項式の別表現とbit順を混ぜない。

復号順: c0をGolay復号→u0→maskを生成→c1 XOR maskをGolay復号→u1→c2,c3をコピー。無保護のu2/u3に訂正数を発明しない。

PCの検証用FEC手続き (SPEC_DECISION): 4096個のuからコード語を定義式で独立生成し、Hamming距離を最小化する。G23のminimum distanceは7、G24は8で、3 bit以内を訂正できる。G24の距離4は検出可能だが一意訂正できず、erasureとする。G23はperfect codeで、4 bit以上でも別のコード語へ誤訂正し得る。低い訂正数だけで送信内容の正しさを保証しない。全コード語の線形性/重み検査結果はTEST_PLANに記す (INFERRED、数学的検査)。

ε0/ε1は受信語と採用候補コード語の距離（標準では訂正または検出数）。S01は特定の復号アルゴリズムを指定せず、最大訂正/検出能力を要求する。版0.4は下記の手続きIDでdistance4時の候補と報告ε1まで固定する。これは送信された正しいu0/PNを回復したという意味ではない。soft decision/LLRの完全契約と、異なるtie選択手続き間の製品一致は未検証。

### 4.1.1 全hard入力に対するFEC参照手順

手続きID `FEC-HARD-P23-v1` (DEC-075..077)。S36 NASA/JPL論文 §III p.202..203、Fig.1 p.206は、追加parityを除いた23bit語を3誤り訂正してからparityを照合し、4誤りを検出する方法を示す。これは一般Golayの一次資料で、DVSI内部実装を開示するものではない。本書はS01の行列/LSB parityに適合させ、候補距離の報告と失敗時PN計算をSPEC_DECISIONとして定義する。S01 §14 p.66のアルゴリズム選択の自由の範囲で、hard decoderの方法を選んだもの。soft decoder/後発S22の連動候補最適化ではない。

1. `y0=c0>>1` とし、附録BのG23全4096語に対するHamming距離最小の一意な語 `z0=u0_candidate·G23` を選ぶ。距離 `d23=popcount(y0 XOR z0)` は必ず0..3。bit0以外を除去したり、別のGolay bit順を使わない。
2. `δ=(c0 AND 1) XOR (popcount(z0) mod 2)`。`ε0=d23+δ=popcount(c0 XOR (u0_candidate·G24))`。ε0は0..4。`detected_failure=(ε0=4)`、`u0_trusted=(ε0≤3)`。ε0≤3なら候補はG24についても一意。ε0=4の候補を訂正済みinformationとして公開しない。
3. failureの有無にかかわらず、**診断候補** `u0_candidate` から§4.2のPNを生成する。`y1=c1 XOR mask(u0_candidate)` のG23最短語 `z1=u1_candidate·G23` を一意に選び、`ε1=popcount(y1 XOR z1)`、0..3とする。`u1_trusted=u0_trusted`。報告ε1はこの候補PNに対する距離であり、送信されたu1への真の誤り数ではない。quality pair(3,3)のframe invalid判定はこのFEC flagとは別に§10で行う。
4. `εT=ε0+ε1` を返す。u2/u3は受信値のコピーで、検証済みフラグを立てない。failure時はb0/tone/voiceを有効として復号せず、§10のinvalid判定へ進む。ε1を0で埋めたり、ε0=4を3へclampしたりしない。

G23のperfect性は `4096·(1+23+253+1771)=2^23` とdistance7から導ける。G24の候補がdistance4で真の最短候補にもなることは、別の距離3以下の語があれば候補間距離が7以下になりdistance8に反するため。4距離候補の一般的一意性は成立しない。附録Bでsyndromeを検算すると、weight0..3の2325 syndromeとは別にweight4の1771 syndromeがあり、各々に6個のweight4 maskが対応した (INFERRED、TEST_PLAN §4.2)。punctureしたG23が選ぶ一つで手続きを固定するので、G24の候補を小さいu順で選ぶ別手順とはfailure時のε1/εRが異なり得る。

任意の正しい長さのCODE72/DIBIT36に対してFEC報告を生成できる。ε0≤3でも5bit以上の誤りの誤訂正は検出できないことがある。`trusted`はこの手続きの受理条件を満たす意味であり、通信路に実際に3bit以下の誤りしかなかったとの証明ではない。完全PCM処理の未解決事項は別に残る。

### 4.2 modulation

S01 §14.3 Eq193〜195 (CONFIRMED): `pr0=16·u0`、`prn=(173·pr(n−1)+13849) mod 65536`、n=1..23。`mask(23−n)=floor(prn/32768)`。各フレームで再seedする。speech noise RNGとは別物。整数は非負、乗算中間値は32 bit以上で保持する。これはc1だけにXORする。DEC-015。

### 4.3 interleave

附録CはS28 Annex H p.41の全36 symbolを採用する (CONFIRMED、DEC-016)。symbol34 Bit1=`c0(6)`。全72 cellはc0の24 bit、c1の23 bit、c2の11 bit、c3の14 bitをちょうど1回ずつ含み、全単射である。S01 Annex S p.143は同じcellだけ`c0(5)`と印刷し、symbol0 Bit0と重複する。両版の画像で差を確認した。旧版の明示値を採用したもので、2014年版の公式corrigendumを発見したとの主張ではない。U-002は復元プロファイルについてRESOLVED。

## 5. 変数と中間表現

| 本書 | S01 | 意味・単位・添字 |
|---|---|---|
| F[b0] | Annex L / S28 Annex Aのω0列 | 印刷数値を保持。復元プロファイルではcycles/sample (§6.1の導出) |
| ω | ω̃0 | 合成で用いる基本角周波数 rad/sample |
| f | ω/(2π) | cycles/sample。Hz値は8000f |
| L | L̃ | harmonic数、9..56。voiceは表で直接決定 |
| v[l] | ṽ_l | decoded V/UV、l=1..L、1=V/0=UV |
| γ | γ̃(0) | log spectral gain。線形PCM gainではない |
| G[m],R[m] | G̃_m,R̃_m | transformed PRBAとinverse DCT結果、m=1..8 |
| J[i],C[i,k],H[i,j] | J̃_i,C̃_i,k,H̃_i,j | 4ブロックの長さ/DCT/HOC、i=1..4 |
| T[l],Λ[l],M[l] | T̃_l,Λ̃_l,M̃_l | residual、log magnitude、unenhanced magnitude |
| E[l] | M̅_l | enhancedかつ必要なsmoothing後のsynthesis magnitude |
| ψ[l],φ[l] | ψ_l,φ_l | 蓄積位相・合成用位相、rad、1..56 |
| lastVoice | (−1) in §13.4 | tone/silence/erasureを除く最後の有効voice |
| prevSynth | (−1) in §11/14.6 | 合成/反復の直前フレーム。lastVoiceとは別 |

データ構造の論理契約 (SPEC_DECISION、DEC-017):

* AMBE2Frame: profile_id、format、bits、timestamp、missing、任意の通信路quality。
* FECResult: u[4]、ε[2]、εT、εR、detected_failure、correction metadata。
* QuantizedParameters: frame_type、b[9]。toneではToneParametersへ分岐。
* MBEParameters: ω、L、v[1..L]、γ、Λ、M、E、phase φ。gainを追加でEに乗算しない。
* PCMFrame: 160個の浮動小数sample、付随status。PCM16化は明示した別手続き。

FECResultには `fec_procedure_id`、`u_candidate[0..1]`、`u0_trusted/u1_trusted`、`d23/δ` を追加する。failure時の候補と受理したuを混同しない。FEC単体はstatelessでεRを更新せず、上位のquality処理がprev εRから計算する。εR欄はその処理後の付随結果である (SPEC_DECISION)。

## 6. Pitchとvoicing

### 6.1 pitch

S01 §13.1/Annex LとS28 §4.1/Annex A (DEC-018): voiceは`(F,L)=PITCH[b0]`。全120行が両規格で数値一致する。原文の見出しω0と角周波数範囲には単位不整合がある。復元プロファイルでは `f=F[b0]; ω=2πf; Hz=8000f` と明示する (INFERRED / DERIVED_RULE、U-003)。導出根拠は、S02 col.11 Eq[1]の量子化関数 `floor(−195.626−45.368·log2(f))`、S28 §4.1の角周波数範囲、S29 Chapter3のharmonic角周波数定義である。全120行をFのまま同関数に入れると元のb0へ戻り、F/(2π)ではそうならない。表を連続式で再生成せず印刷小数を使う。公式の見出し訂正や製品PCM一致はUNVERIFIED。

| b0 | f cycles/sample | ω rad/sample | Hz | L |
|---:|---:|---:|---:|---:|
| 0 | 0.049971 | 0.3139770529850711 | 399.768 | 9 |
| 60 | 0.019983 | 0.12555689199336967 | 159.864 | 23 |
| 119 | 0.008125 | 0.05105088062083414 | 65 | 56 |

**Lは表から取る。** 別文献のfloor関数やIMBEの式で置換しない。表の丸めを連続式から再生成しない。silenceは`ω=2π/32,L=14,v[l]=0` (Eq143〜145、CONFIRMED)。erasure/toneでpitch表を範囲外参照しない。

### 6.2 V/UV

S01 §13.2/Annex M (DEC-019〜021): VUV[b1]は8要素、index j=0..7。`v[l]=VUV[b1][j_l]`。silenceは全0。voicing bitを前frameから単純補間する規定はこの量子化部分にない。合成時は前/現voicingの組合せによる遷移を処理する。

原文Eq147は`j_l=floor(16·ω/(2π))`でharmonic lを含まない。S28 Eq5と公開草案S30 Eq5にも同じ欠落がある。`floor(16·l·f)`は500 Hzごとの8帯域を割り当てる候補 (INFERRED、未採用)。S02 col.11 Eq[2]は `B_k=floor((k−0.25)/(16f))`、`B_k<l≤B_(k+1)`を指定する。これは単純候補と同じではない。例えばb0=0,l=1では前者のj=0、特許区間のk=1で、b1=14のvが変わる。TIA literalの正式意味は未確認。U-004は§6.4の明示referenceについてPARTIALへ進める。境界offsetや丸めを混ぜない。

VUVが全列同じならjを決めなくても結果は一意である。S01/S28表でb1∈{0,1,3}は全V、b1∈{16..31}は全UV。それらとsilenceを§12.1/12.2の厳密subsetへ通せる。他のb1は従来subsetでは`SPEC_UNRESOLVED(U-004)`とする。公開資料の500Hz区分を明示採用する参照profileでは§6.4/12.5に従い全b1を展開できる。profileを暗黙に切り替えない。

### 6.3 mixed帯域の追加照合と判別条件

S02 Eq[2]のfloor記号と厳密区間をPDF画像で再確認した。S17の米国継続公報にも同じoffset式があり、S20の日本公開公報も8×500Hz帯域と同じharmonic区間を記す。decoderでの単純500Hz割当を独立に確定する記述は取得できなかった。S32のtranscoderは8帯域への変換を記すが、Half-Rate harmonic→列の境界式は示さない。

候補を別々に数学展開する (DEC-069、INFERRED、どちらも未採用)。A=`floor(16lf)`。BはS02の `B_k=floor((k−0.25)/(16f))` と `B_k<l≤B_(k+1)` から、整数lに対して **`k=ceil(16lf+0.25)−1`** となる。等号時を含むため一般式を単にfloorへ置き換えない。これはencoder側のenergy区間を逆に解いた結果であり、標準decoderの訂正を証明しない。

附録Dの印刷小数を厳密な有理数として120 pitch×全harmonicを検査した。3097 harmonic中756でA/Bの列が異なり、`16lf+0.25` が整数になるcaseは0だった。120×32 VUV組合せで両候補の全harmonic vが一致するのは2621組、そのうちuniform以外は341組。一致しただけで候補が網羅的・正しいと証明されたわけではないので、341組を受理範囲へ追加しない。

| b0 / f / L | AとBで列が異なるharmonic l |
|---|---|
| 0 / 0.049971 / 9 | 1,5,6 |
| 64 / 0.018805 / 24 | 3,6,13,16,23 |
| 119 / 0.008125 / 56 | 6,7,14,15,22,23,29,30,37,38,45,46,52,53 |

S01/S28のliteral式は全pitchで `floor(16f)=0` となり、harmonicに依存しない。候補Aを意図と推定する理由にはなるが、訂正根拠にはならない。TIA正式訂正/製品mappingの同定には正式な訂正文か、同一profileの独立parameter観測が必要。TEST_PLAN §3.1に差が出るbit入力を固定した。

S01 Annex MとS28 Annex Bの32×8値は全行一致する (CORROBORATED)。復元プロファイルはこの標準表を固定し、S02 Table2に置換しない。index3,13,15は標準ではFF/E0/E0、特許ではFE/C0/80。特許は複数の実施形態とupgradeを記載しており、差の歴史的理由はUNKNOWNでも、本書がどの表を使うかは確定できる。U-005は標準表選択についてRESOLVED、特定DVSI製品/DCRとの差は未検証。b1=17..31をreservedとして自動erasureにしない。

### 6.4 公開500Hz区分に基づく明示参照規則

調査方法を再検討した。S02 Fig.4のunit415/Eq[2]はencoderのenergy/error metricを集計する区間であり、それを逆に解いたBは**decoderのharmonic列割当を直接定義した式ではない**。A/Bを同一decoderの同等の明示仕様として扱う根拠はなかった。ただしこれだけでAがTIAの公式訂正と証明されるわけでもない。そこで、資料から合理的に再構築する参照規則と、公式訂正/製品適合の検証を分ける (DEC-110)。

参照mapping `M500-CENTER-v1` はS02の明記する8個のnominal 500Hz区分を**明示採用**する (INFERRED / SPEC_DECISION)。S01/S29のharmonic合成の角周波数lωから、中心周波数はH_l=8000·l·f Hz。区分 `[500j,500(j+1))`、j=0..7のどこにH_lが入るかを求めれば、

**`j_l=floor(H_l/500)=floor(16·l·f)`、`v_l=VUV[b1][j_l]`**。

これはS01 Eq147へlを補う最小の再構築とも一致する。採用対象はS01/S28の標準VUV表で、S02 Table2の異なる行を取り込まない。encoderの0.25 offset、3-harmonic bandのk_l、voicing smoothing後のvbarをこのraw v展開へ混ぜない。S02のnominal区分をTIAの正誤表そのものとして扱わず、mappingの信頼度をCONFIRMEDへ昇格させない。

附録Dの印刷fは6桁小数なので、`Fmicro = f×1000000` は厳密整数。実行規則は **`j_l=(16·l·Fmicro) div 1000000`** (非負整数除算)で固定できる。120 pitch/3097 harmonicでjは全て0..7、境界等号は0件、16lfから最寄り整数までの最小距離は1/625=.0016だった (DEC-111)。独自clampやfloatのepsilonで列を変更しない。silenceはEq145の全UVを優先してmappingを呼ばない。b0=120..127はpitch表の範囲外なのでこの式に渡さない。

全120 pitch×32 VUV行について、b0昇順→b1昇順→l=1..Lの順にv_lを1byteの0/1として連結すると99104byte、SHA-256は `02513b84dde30738f3d94d4539846fe4fa40b094921638982d52cf5b73668e19`。これは本参照規則/印刷表からの導出checksumで、公式bit→PCM vectorではない。

使用側がprofile `HR-PUBLIC-500HZ-v1` とmapping IDを指定したときだけ、この規則を適用する。従来の§12.1..12.4が拒否したmixed frameを暗黙のfallbackで成功させない。**参照profileの実装判断は固定できたが、TIA literalの正式訂正・DVSI/特定DCR製品との一致はUNVERIFIED**。U-004は参照profileについてPARTIALへ進め、残る同定/適合はU-014と区別する。

## 7. Gainとスペクトルの復元

### 7.1 gain

S01 §13.4.1 Eq168、Annex O (CONFIRMED、DEC-022):

`Δγ = GAIN[b2]`、`γ = Δγ + 0.5·lastVoice.γ`、初期lastVoice.γ=0。

silenceもこの式を使うが、lastVoiceをsilenceで更新しない。gainの範囲clippingや独立sample内gain補間は規定されていない。補間は復元したharmonic magnitudeに対して合成段階で行う。附録Gの数値を別単位のdBと解釈しない。

### 7.2 PRBA、4ブロック、HOC

S01 §13.4.2 Eq169〜178、Annex N/P/Q (DEC-023〜027):

`G[1]=0; G[2..4]=PRBA24[b3]; G[5..8]=PRBA58[b4]`。

`α(1)=1; α(k)=2 (k>1)`。

`R[i] = Σ(m=1..8) α(m)G[m] cos(π(m−1)(i−1/2)/8)`、i=1..8。

S01 Eq169は総和の下添字がiだが、S28 §4.4.2 Eq27 p.10は上式どおりm=1..8と明記する。画像確認済み。版0.3はS28の式を採用する (CONFIRMED、U-006 RESOLVED)。

`C[i,1]=(R[2i−1]+R[2i])/2`、`C[i,2]=(R[2i−1]−R[2i])/(2√2)`、i=1..4 (Eq171〜178、CONFIRMED)。`(J1,J2,J3,J4)=BLOCKS[L]`、sum J=L。連続するharmonic順に4ブロックを連結する。

`H[i,1..4]=HOC_i[b(i+4)]`。復元プロファイルは **C[i,1..2]を保持し、3≤k≤min(J_i,6)ならC[i,k]=H[i,k−2]、7≤k≤J_iならC[i,k]=0** とする (INFERRED / DERIVED_RULE、U-007)。根拠: S28 §4.3.2 p.9が `H[i,j]=C[i,j+2]` を明記し、§4.4はencodingの逆操作を指定する。S02 col.14..15は先頭2係数をPRBA、それ以外をHOCに分類し、4要素の表を使い、超過要素を0へ復元すると明記する。この添字対応を代入するとC3..6へのH1..4配置以外は生じない。J_i≤2ならHOC処理を実行せず、既存C1/C2を0にしない。J=3,4,5はHの先頭1,2,3個、J≥6は4個を使う。

S01 Eq179/S28 Eq37の印刷条件は`2≤k≤J_i and k≤4`で、H0とC2衝突を要求してしまう。公式訂正は未取得だが、版0.3では前向きの明示定義から導いた実行規則を固定した。規格のliteral適合や製品との一致までCONFIRMEDに昇格しない。

### 7.3 inverse transformと予測

S01 Eq180〜187 (CONFIRMED、上流pitch/HOC導出のINFERREDを継承、DEC-028〜031):

`c[i,j]=Σ(k=1..J_i) α(k)C[i,k] cos(π(k−1)(j−1/2)/J_i)`。

順にc[1,*],c[2,*],c[3,*],c[4,*]を連結してT[1..L]にする。直交正規化DCTライブラリの係数をこの式に直接入れない。

`x_l=(lastVoice.L/L)·l; q_l=floor(x_l); δ_l=x_l−q_l`。

境界: `lastVoice.Λ[0]=lastVoice.Λ[1]`、`lastVoice.Λ[k]=lastVoice.Λ[lastVoice.L] (k>lastVoice.L)`。

`P_l=(1−δ_l)lastVoice.Λ[q_l]+δ_l lastVoice.Λ[q_l+1]`。

`Γ=γ−0.5 log2(L)−(Σ T_l)/L`。

`Λ_l=T_l+0.65P_l−0.65(Σ P_λ)/L+Γ`。

初期lastVoice.L=15、全lastVoice.Λ=1。係数0.65は固定、別rateのpitch依存予測係数に置換しない。μΛ=(ΣΛ)/Lは、この式から`γ−0.5 log2 L`になる (INFERRED、検査用恒等式)。lastVoice更新は有効voiceが全復号処理を終えた後だけ。enhancement後のEをΛへ戻してはいけない。

### 7.4 線形magnitude

S01 Eq188 (CONFIRMED、DEC-032):

`M_l=exp(0.693Λ_l)` if v[l]=1。

`M_l=(0.2046/√ω)·exp(0.693Λ_l)` if v[l]=0。

原文の0.693を自動的にln(2)に置換しない。指数関数のbaseはe。無声音の係数をvoiced branchに入れない。ω単位のU-003はこの振幅にも影響する。オーバーフローや非有限値を正しい音声として処理せずinvalid numeric statusを返す。安全clampの追加はOPTIONAL ENHANCEMENTであり、規定値はUNKNOWN。

## 8. Spectral enhancementとadaptive smoothing

S01 §15は§8をHalf-Rateに適用する (CONFIRMED、DEC-033〜035)。

`RM0=Σ M_l²; RM1=Σ M_l² cos(ωl)`。

`W_l=√M_l · [0.96(RM0²+RM1²−2RM0RM1 cos(ωl))/(ω RM0(RM0²−RM1²))]^(1/4)`。

`E'_l=M_l` if 8l≤L、otherwise `E'_l=M_l·min(1.2,max(0.5,W_l))`。

`a=√(RM0/Σ(E'_l)²); E_l=aE'_l`。

`SE=max(10000,0.95·SEprev+0.05·RM0)`、初期75000 (Eq105〜111/Annex A)。EとMを別保存する。RM0=0やRM0²=RM1²での特異点の標準処理はUNKNOWN (U-011)。

S01 §2 p.3/PDF17は**Sections9/11をHalf-Rateにも使う**と明記する (DEC-113、CONFIRMED)。以前の「§9の適用自体がUNVERIFIED」という説明は広すぎたため訂正する。未確定なのはEq112のε4対応とτ初期値である。Half-Rate §14.5はε0,ε1だけを定義し、Full-Rateのcodeword4を参照するε4との接続を示さない。**ε4=0と置く根拠は未確認**。smoothing全体を無効にする理由にもならない (DEC-036/037、U-010)。確定分岐や出力不変性を使う経路は以下と§12に分ける。

`VM=∞` if εR≤0.005 and εT≤4。

otherwise `VM=45.255·SE^0.375/exp(277.26εR)` if εR≤0.0125 and ε4=0、その他 `VM=1.414·SE^0.375`。

`vbar_l=1` if E_l>VM、その他decoded v[l]。

`AM=Σ E_l; τ=20480` if εR≤0.005 and εT≤6、その他 `τ=6000−300εT+τprev`。

`aM=1` if τ>AM、その他 `aM=τ/AM`; 全EにaMを乗算する。順序はenhancement→voicing smoothing→magnitude smoothing。AM=0、τ<0、最初のframeが高errorの場合も未解決である。

誤りのない連続入力に限定すると、初期εR=0、全frame εT=0より常にεR=0である。この場合はVM=∞、vbar=v、τ=20480で、ε4もτprevも参照しない。Eの和が20480を超えれば全Eを20480/AM倍し、それ以外はそのまま。このclean経路は式から一意に決まり、smoothingを任意に無効化したものではない。高error分岐のUNKNOWNは残す (DEC-067)。

同じ既知分岐は **εT≤4かつ更新後εR≤0.005** でも使える。両条件が成立すればVM=∞に加えてεT≤6でもあるためτ=20480が確定し、ε4/τprevは参照されない (DEC-070、INFERRED)。訂正数が非zeroという理由だけで実装を拒否する必要はない。ただし各frameで累積εRを更新して判定する。初回に通った訂正数を全streamへ許可する規則ではない。§12.2がこの条件を実行契約にする。

**decoded vが全1なら、Eq113の両分岐が1となり、vbarも全1である** (DEC-084、FORMULA_DERIVED)。このときVMの数値とε4を計算する必要がない。VM=∞やε4=0と置いたという意味ではなく、未確定分岐の出力が一致するため依存が消える。SEは通常どおり更新する。τは別の履歴変数なので省略しない。既知の低誤り率frameでτ=20480が一度確定した後は、quality判定を通るεT≤5についてEq115/116を逐次実行できる。追加分岐の増分6000−300εTは4500..6000で正、低誤り率分岐へ戻ればτは20480に戻る。従ってこの履歴ではτ≥20480、AM>0で振幅scaleは0<aM≤1となる (DEC-085)。§12.3に範囲と拒否条件を固定する。初回から高誤り率、VM候補によって判定が異なる無声音、tone/PLC後のτは依然UNKNOWN。候補一致で追加できる範囲は§8.2/12.4に定義する。

### 8.1 正常入力の数値定義域

以下は印刷表と式からの数学的導出/数値検算 (INFERRED、DEC-068)、規格に新たなepsilonやclampを追加するものではない。§12.2もsmoothingが同じ既知分岐なので、ここに示すparameter/noiseの定義域を引き継ぐ。§12.3/12.4もMの復元とenhancementは同じで、既知τ履歴からのaMは0<aM≤1。τ/phase等の長時間累積は有限値を検査し、上界を仮定したclampを追加しない。

* pitch全120行で0.416691≤Lf≤0.462592、silenceはLf=0.4375。したがって全harmonicで0<ωl<π。有限ΛからのMは正で、|RM1|<RM0、enhancement分母は正となる。
* 全GAINから−4≤γ≤13.749。PRBA表の各列絶対最大値の和による上界は|R|≤8.683984。C1/C2とHOC表から|T|≤24.297251948230958。予測のrangeは過去rangeの0.65倍以下なので、初期Λ=1から全連続voice/silenceのΛ range幅は138.8414397041769以下。mean Λ=γ−0.5log2Lより、−145.7451171652057≤Λ≤151.00547720345574、exp引数は約−101.002..104.647以内。この保守的上界はPC IEEE754 doubleのexp、M²、RM0²のoverflow/underflowを避ける。float32にはこの保証を移さない。
* 全pitch/silenceのDFT帯域は最低2 bin、最高の上端ceil(bL)≤123。推奨LCGはmod53125で全周期53125、160ずつ進むframe開始位置は10625通り。全開始位置についてdouble FFTで正側bin1..123の隣接2 bin energyを検査し、最小29661504.810990993 (>0)だった。従ってこのseed/window/連続shiftでband正規化ゼロは観測されない。数学的厳密非零証明ではなく全有限状態の浮動検算で、他RNG/FFTや自由初期stateへの保証ではない。
* 0≤n<160でOLA分母の最小値は0.5。Eは正なのでAM>0、clean経路のτ=20480も正である。

外部から壊れたstateを注入する場合、OPTIONAL処理、tone/mute後の未定義state、float32、異なるnoise列はこの証明範囲外。非有限値・分母0を検出してNUMERIC_INVALIDを返すAPI方針は保持する。U-011はclean/double経路について実装障害を縮小し、一般例外と移植はOPEN。

### 8.2 閾値候補の一致による無声音の判定

S01 Eq112/113の式を再取得画像で照合し、未定義ε4を仮定せず**結果だけが一意な範囲**を導出した (DEC-089、FORMULA_DERIVED)。ここでRは更新後εR、Eはenhancement後・magnitude smoothing前の値。SEも現frameの更新値を用いる。有限SE≥10000、quality通過後のT=εT≤5、既知τ履歴を前提とする。これはHalf-Rateのε4の正式定義を補ったものではない。

| 条件 | 許されるVMの集合 | vbarの決定 |
|---|---|---|
| R≤.005かつT≤4 | {∞} | decoded vを保持 |
| R>.0125 | {B}、B=1.414·SE^.375 | 各lでE_l>Bなら1、その他v_l |
| 上記以外 | {A,B}、A=45.255·SE^.375/exp(277.26R) | 下記の全候補一致を要求 |

集合{A,B}の行ではVMlo=min(A,B)、VMhi=max(A,B)。v_l=1は常にvbar_l=1。v_l=0ならE_l≤VMloでvbar_l=0、E_l>VMhiで1、**VMlo<E_l≤VMhiならSPEC_UNRESOLVED(U-010)**。全harmonicが一致して初めてframeを受理する。A=Bなら中間区間は空である。strict E>VMのためE=VMloをUV、A≠BでE=VMhiを未解決として扱う。比較が非有限ならNUMERIC_INVALIDとし、許容誤差で境界を移動しない。

R=.95·Rprev+.001064T、Rprev≥0から、R≤.005でT=5は到達しない (.001064×5=.00532)。従ってこの履歴で集合{A,B}の行は実際には.005<R≤.0125に限られる。VMは候補集合としてtraceし、ε4の値・実際に通った分岐はUNKNOWNのままにする。SE=10000/R=.006ではA=271.13878207411005、B=44.71460611478088。decoded UVのE=40はUV、E=100は未解決、E=300はV。これは局所の手動parameter fixtureで、これらの値を持つ実bit入力の存在を保証しない。

raw decoded vがuniformでも、Eのharmonic差によってvbarがmixedになることはある。このmixedは既に復号済みharmonic上でEq113が生成するもので、未知のVUV codebook列割当U-004を呼ばない。Mの復元にはraw v、合成のUVフィルタ・voiced遷移・Luvにはvbarを用いる。vbar決定後にEへaMを掛け、前frameのvbarと最終Eを保存する (DEC-090)。§12.4がこの導出を実行契約にする。

### 8.3 ε4の欠落が実際のbit入力へ影響する反例

U-010は単なる文書上の気になる点ではなく、公開式だけでは出力が一意にならない入力がある (DEC-115、FORMULA_DERIVED)。INFO49 `08 f0 00 00 08 00 00` はb0=0/b1=16/b2=31/b3..8=0、L9/raw v全UV。初期stateから同じparameterを2frame続け、最初はclean、2番目は報告quality=(3,2)/T5とする。M500の未同定と関係なく、uniform表でraw vは確定する。

1frame目γ=6.874496、RM0=4917.095227112989、SE=71495.85476135564、τ=20480。2frame目はγ=10.311744、Rtest=.00532、RM0=2176047.741972662、SE=176723.44912192097。enhancement後のE1/E2/E4は141.96828178799527/191.47754469293417/449.6857436877999である。Eq112の候補A=961.1860297039955、B=131.27581603473257なので、

* ε4=0でAを選ぶ場合、vbarでVになるのはl3だけ。
* ε4≠0でBを選ぶ場合、Vになるのはl1/l2/l3/l4。

既知τprevから2frame目τ=24980、AM=2347.752783644992でscale=1となり、この差を振幅scaleが消すこともない。選ばれるUV filter/voiced成分/Luv/位相が異なる。従って、Half-Rateに存在しないcodeword4のε4を未定義のままでは両方を満たす一意PCM/stateを決定できない。公式対応規則か同一profileの独立観測が必要である。§12.4/12.5は中間区間の候補不一致を検出して拒否する。未知ε4の値を発明しない。

対応する本書CODE72はclean `08 f5 5e 45 c9 fc 00 10 00`、c0低3bit/c1低2bitを反転したT5 `08 f5 59 45 c9 fa 00 10 00`。これは公開FEC/parameter式から作成した反例で、実機のε4やPCMの観測値ではない。詳細はTEST_PLAN §4.5。

## 9. 音声合成

S01 §13.4は§11の合成を指定する。以下はその共有MBE合成、N=160。Eとvbarを用いる。rad/sampleとHzを混同しない。DEC-038〜047。

### 9.1 window、noise、無声音

Annex Iを次の区分式で完全表現できる (全211印刷値と一致したINFERRED表現):

`wS(n)=1` if |n|≤55、`(105−|n|)/50` if 55<|n|≤105、その他0。両端0なので非ゼロ長209。Annex CのwR[-110..110]は附録Jに全221値を収録。

推奨noiseは`u(n+1)=(171u(n)+11213) mod 53125`、`u(−105)=3147` (Eq117)。任意平均のnoiseを許す原文の範囲内で、本リファレンスはこの列を選択する (SPEC_DECISION)。毎frame160 sample進め、重複49 sampleを保持する。毎frame3147へresetしない。位相noiseも同じframeのu(l)を使う。

`U(m)=Σ(n=−104..104) u(n)wS(n)exp(−j2πmn/256)`、m=−128..127。

`a_l=256(l−0.5)ω/(2π); b_l=256(l+0.5)ω/(2π)`。

`γw=(Σ(n=−110..110) wR(n))·√[(Σ(n=−104..104)wS(n)²)/(Σ(n=−110..110)wR(n)²)]`。

各bandは現frameの**vbar_l**で判定する。vbar_l=1ならU'[m]=0、0なら`U'[m]=γw E_l U(m)/√[(Σ(η=ceil a_l..ceil b_l−1)|U(η)|²)/(ceil b_l−ceil a_l)]`。Eはmagnitude smoothing後の値。raw vでUVフィルタを選ばない。S01 §11冒頭/§11.1 p.51/PDF65は合成入力をenhancement/smoothing後のモデルと明記する (DEC-090)。

適用bin区間は **`ceil a_l ≤ |m| < ceil b_l`** とする。S29 §11.2 Eq119/120 p.58..59 (PDF74..75)の印刷式に明記され、正規化の和とも一致する (CONFIRMED)。S28が参照する合成はこのS29のChapter11である。S01のinclusive印刷との差を記録し、復元プロファイルはS29を採用する。隣bandは重複せず、`|m|<ceil a_1`または`|m|≥ceil b_L`のbinは0。FFTのsigned mは実装index `(m mod 256)`と対応させる。U-008 RESOLVED。

IDFTは **`uW(n)=1/256·Σ(m=−128..127)U'(m)exp(+j2πmn/256)`**、−128≤n≤127。S29 Eq125 p.59は正の指数、総和添字m、係数1/256を明記する (CONFIRMED)。S01の負の指数/添字nとの差を画像確認した。符号と1/256をライブラリと二重に適用しない。実数noiseと|m|による実係数のフィルタは共役対称性を保ち、逆変換の実部を使用する。浮動演算の微小な虚部は検証traceに記録する。

`sUV(n)=[wS(n)uW_prev(n)+wS(n−N)uW_cur(n−N)]/[wS(n)²+wS(n−N)²]`、0≤n<N。uWは−128..127以外0、wSは指定support以外0。windowを掛けずにnoiseだけ足してはいけない。正規化energyゼロの分岐はUNKNOWN。

### 9.2 位相

毎frame、l=1..56すべてで`ψcur_l=ψprev_l+(ωprev+ωcur)lN/2` (Eq139/本文)。初期ψ=φ=0。

`Luv = count(vbar_l=0)`。`ρ_l=2πu(l)/53125−π`。

`φcur_l=ψcur_l` if l≤floor(Lcur/4)、その他 `ψcur_l+(Luv/Lcur)ρ_l`、対象はmax(Lprev,Lcur)まで (Eq140/141)。位相はbitstreamから送られない。Lが減少したharmonicのψも更新し続ける。

### 9.3 有声音と遷移

Lを超えるharmonicはM/E=0、UVとする。`sV(n)=2·Σ(l=1..max(Lprev,Lcur)) h_l(n)` (Eq127)。factor2を落とさない。

`old_l=wS(n)Eprev_l cos(ωprev·n·l+φprev_l)`。

`new_l=wS(n−N)Ecur_l cos(ωcur·(n−N)·l+φcur_l)`。

| 前frame保存vbar→現frame vbar | h_l(n) |
|---|---|
| UV→UV | 0 |
| V→UV | old_l |
| UV→V | new_l |
| V→V、l≥8 または abs(ωcur−ωprev)≥0.1ωcur | old_l+new_l |
| V→V、l<8 かつ小さいpitch差 | A_l(n)cos θ_l(n) |

`A_l(n)=Eprev_l+(n/N)(Ecur_l−Eprev_l)`。

`Δφ_l=φcur_l−φprev_l−(ωprev+ωcur)lN/2`。

`wrapπ(x)=x−2πfloor((x+π)/(2π)); Δω_l=wrapπ(Δφ_l)/N`。

**`θ_l(n)=φprev_l+(ωprev·l+Δω_l)n+l(ωcur−ωprev)n²/(2N)`**。S29 Eq136 p.61 (PDF77)にこの形が明記される (CONFIRMED、U-009 RESOLVED)。S01の二次項はωcur側にlが余分に印刷されている。旧公式規格を採用するので一定pitchなら二次項は0、θ(0)=φprev、θ(N)はφcurに2π整数分だけ異なる。公式2014 corrigendumの発見という意味ではない。

### 9.4 出力

`s(n)=sV(n)+sUV(n)` (Eq142)。160 sample/frame。追加の自動AGC、DC removal、帯域フィルタ、de-emphasis、44.1kHz変換はcodec coreに含めない。今回の出力要件は8 kHzであり、ゆっくり動画制作の音声設定は適用しない。

S28 §3が参照するS29 Chapter4 p.6..7/PDF22..23は、digital reference pointを8kHz、A/DとD/Aの値域を−32768..32767、codecの入出力利得を0dBと定義する (DEC-072、CONFIRMED、PDF画像確認)。M/Eやs(n)を勝手に±1へ正規化してPCM16へ再拡大しない。ホスト丸めとtoneのfull-scale peakの整数定義までは、この値域だけで確定しない。

PCM16保存契約 (SPEC_DECISION): 浮動sampleを最も近い整数へ丸め、exact .5は0から遠い側、−32768..32767へsaturateしlittle-endianで格納する。丸め前のs(n)も検証用に保存する。標準による同一PCM丸め方式の指定は未確認。peak scale、toneのdual amplitudeと位相継続を含め、公式出力との一致はU-013/U-014で検証する。

## 10. Frame error、欠落、状態

S01 §14.5〜14.7 (CONFIRMED、DEC-048〜051): `εT=ε0+ε1`、`εRcur=0.95εRprev+0.001064εT`、初期0。

§3.1でERASUREに分類された非markerのb0、ε0≥4、またはε0≥2かつεT≥6ならinvalid。toneのinvalid IDもframe repeat。toneに通常voice配置を適用したb0_voice_layoutの120..123をerasure条件へ入れない。invalidではω,L,K,v,M,EをprevSynthから反復する。raw bitsを予測状態へ反映しない。過去PCM160 sampleをそのまま再送する処理とは違い、反復parameterで合成を進める。

εR>0.096、または4連続invalid voiceならmute（4回目のrepeatに代える）。推奨muteは反復parameterの更新をして合成をbypassし、区間[-5,5]の一様comfort noiseを出す。分布・範囲はCONFIRMED、seed/整数化/phase・noise進行の詳細はUNKNOWN (U-012)。ゼロ出力は本書のnormativeなsilence/muteの代用にしない。

| 入力事象 | 必要な扱い |
|---|---|
| error-free / ≤3訂正で復元できたもの | 条件を満たせば有効としてparameter復号 |
| FEC検出failure / invalid b0 | frame repeatまたは上記mute |
| 誤訂正された語 | 上記統計判定でも全て検出できない |
| missing | 外部framing層から明示。1 frame=20msとして扱う契約はSPEC_DECISION。εRの更新値はUNKNOWN |
| 長さ不正・非binary入力・違うprofile | INPUT_INVALID。bitsを補ってcodec frameを発明しない |
| 非有限parameter・数値特異点 | NUMERIC_INVALID。状態を部分commitしない。concealment詳細は未確定 |

OPTIONAL ENHANCEMENT: パケット欠落用減衰、fade、soft-decision FEC、音質改善postfilter、別PLC、comfort-noise RNG追加。独立profileで有効化し、core規定の根拠と混ぜない。

### 10.1 DecoderState

| state | 初期値 | 更新条件・根拠 |
|---|---|---|
| lastVoice.γ | 0 | 有効voiceのみ、§13.4.1 |
| lastVoice.L / Λ | 15 / 全1 | 有効voiceのみ、§13.4末尾 |
| prevSynth.ω / L / K | 0.02985π / 30 / 10 | Annex A共有合成の初期値。Half-Rate predictionのL15と別 |
| prevSynth.M / E | 全1 / 全0 | Annex A。raw/強調後を別保持 |
| prevSynth.v / vbar | 全0 / 全0 | Annex A、harmonic配列へ展開 |
| φ[1..56],ψ[1..56] | 全0 | Annex A、合成ごとに更新 |
| previous uW[-128..127] | 全0 | Annex A、通常合成ごとに更新 |
| noise列 | u(−105)=3147 | Eq117。frame shiftと重複を保持 |
| εR | 0 | §14.5 |
| SE | 75000 | Annex A/Eq111 |
| τM | UNKNOWN | U-010。clean初frameなら式で20480になるが全条件の初期値ではない |
| invalid run counter | 0 (SPEC_DECISION) | validでresetの具体的なtone/mute相互作用はU-012 |
| tone ID/phase history | UNKNOWN | U-013 |
| format/profile、frame時刻 | 明示入力 (SPEC_DECISION) | 型・連続性の検証 |

Annex Aは共有合成の初期化として参照するが、Half-Rateへ明記されたoverrideを優先する。mute/tone後のprevSynthと位相/noise/SEの更新詳細は完全指定を確認できず未解決。lastVoiceはsilence/tone/erasureで更新しない (CONFIRMED)。DEC-052〜054。

### 10.2 quality判定とrepeat経路の追加照合

`FEC-HARD-P23-v1`ではε0∈0..4、ε1∈0..3、εT≤7。従ってqualityだけによるinvalid条件は **ε0=4 または (ε0,ε1)=(3,3)** に整理できる。これはb0 erasure/invalid toneを除外するものではない。20組中15組がquality条件を通り、5組がinvalidとなる (DEC-078、INFERRED)。qualityだけを通る組のεTは最大5。この判定、更新後εR、εR>.096のmute条件は混在V/UVのUNKNOWNと独立に計算できる。

初期εR0なら全hard報告について `0≤εR≤0.14896`。valid品質のεT5を連続させる算術例では45回後.09581955665657337、46回後.09634857882374469となり、46回目でεRによるmute条件を満たす。毎frame quality判定を通ることとmuteされないことは別である。これはquality式のfixtureで、46frameのPCMを実装・検証したものではない。§12.3では先行する初期化frameと全V条件を追加して45回までの実行規則を定義し、46回目のmuteを拒否する。

S01 §13.1 p.59はerasureでモデルを復号せず、type以外のbitを無視する。§14.6 p.71はω/L/K/v/M/Eを反復し、Chapter11で合成を進めると明記する。Annex K Flow Chart9 p.119..120を画像確認すると、repeat経路はVM/AM/τの再計算を迂回し、パラメータ保存へ合流する。ただし図のb0範囲/εT≥11/εR≥.085は**Full-Rateの図**であり、Half-Rateの判定へ取り込まない。この図をHalf-RateのSE更新時点・vbar保存・mute復帰までの完全仕様として使うこともできない (DEC-079)。

前frameが§12.1..12.3の有効voiceでvbar=vなら、反復に使うω/L/v/M/EとChapter11の位相/noise/overlap更新は決定できる。b2等からgain/予測/PRBA/HOCを再復号したり、前PCMをコピーしたり、Eへenhancementを二重適用したりしない。これは**repeat合成の局所契約**。SE/τと反復後の有効voiceへの復帰を含む全DecoderStateの契約はU-012に残り、§12の受理範囲を自動拡張しない。

S40の後発公報は予約pitchを持つframeのモデル反復とquantizer状態保持を説明し、Half-Rateの例に0x78を使う (DEC-087)。S01のerasure120と整合するが、全PLC stateの更新を規定する追加標準ではない。SE/τ/vbar/comfort RNG/tone復帰の不足は埋まらず、公報の非音声data packetや追加FECを本書のvoice入力へ実装しない。

### 10.3 外部missingの入力とチップ測定の区別

S03の公開host interfaceを追加照合した。§5.3.1 p.44..45/PDF55..56ではpacket modeの復号は入力channel packetにより起動し、入力が止まれば最後の応答後に出力も止まる。§5.2/§5.4のcodec modeでは20ms刻みでchannelが必要で、I/O handlerが未受信時にLOST_FRAMEを立てる。従って**packet modeで20ms待つだけの試験はmissing frameのdecoder処理を観測していない** (DEC-094)。本書のmissing入力は外部framing層が明示する事象であり、通信待ち時間からcodecのεR/phase更新を推定しない。

S03 Table15/16 p.36..37/PDF47..48はLOST_FRAME=bit2 (0x0004)、CNI_FRAME=bit3 (0x0008)、TS_ENABLE=bit14 (0x4000)を定める。いずれもchannel dataを無視する入力制御で、normal tone bitstream復号やerasure codewordと同じ試験ではない。CNIは直前silence/default silenceに基づくcomfort noise挿入、旧TIAのerror mute[-5,5]と同一とは確認できない。Table16は要求repeatが2回を超える場合のcomfort noiseを挙げ、S01の4連続invalidでmuteという条件とも適用事象が異なる。lost/cni/invalidを別列で測定し、製品の制御をcore規定へ移植しない。

S03 Chapter10 p.99..100/PDF110..111のerrataを画像で確認した (DEC-095)。Release007より前はPKT_INITがFECのerror mitigation閾値を0へ戻すため、INITの後にRATET/RATEPを再送する必要がある。Release014より前のLOST_FRAME不具合は原文が**codec mode**への影響として記す。packet modeへ同じ不具合を一般化せず、製品ID/VERSTRINGのR番号/動作mode/設定順を保存して検査する。これらはチップの実装条件であり、Half-Rate ε4やτ初期値の正式定義を与えるものではない。未知の内部state・閾値の値はU-010/012に残る。

## 11. Tone frame

S01 §16 Table19/20 (CONFIRMED、DEC-055〜057)。49 information bitの専用配置:

| 場所 | 内容 |
|---|---|
| u0(11..6) | 111111 |
| u0(5..0) | AD(6..1) |
| u1(11..4) | ID(7..0)、copy1 |
| u1(3..0),u2(10..7) | ID(7..0)、copy2 |
| u2(6..0),u3(13) | ID(7..0)、copy3 |
| u3(12..5) | ID(7..0)、copy4 |
| u3(4) | AD(0) |
| u3(3..0) | 0000 |

FEC/modulationはvoiceと同じ。4 copiesの不一致時の投票/tie処理はUNKNOWN。分類は§3.1のmarker優先規則を使う。toneではTable12/15..18のvoice配置を無視するという§16冒頭の明示指示を守り、b0_voice_layoutでerasure/silenceへ振り分けない。toneのPCM/復帰stateは引き続きU-013である。

ADは0..127、最大+3.17 dBm0/最小−87.13 dBm0、約0.711 dB/step。通常音声合成をbypassし有効IDのtoneを生成、ID255はADにかかわらず0。ID0..4、123..127、164..254はinvalid erasure。single ID5..122は`31.25·ID Hz` (5=156.25、6=187.5)。dual tone ID128..163のfrequencyは附録K。Table19をencoderのtone detection仕様に拡張しない。

toneの絶対PCM amplitude、dual tone各成分への配分、開始位相・連続frame/tone→voice状態、copy投票はUNKNOWN。§17の**Full-Rateへの変換用**Eq209（16384を使うMBE amplitude）をHalf-Rate直接tone PCMに流用しない。

### 11.1 tone相対レベルとPCM校正の境界

S28 §7.2 p.21/PDF32の0.711dB/stepから、単一toneのpeak比は `A(AD)/A(127)=10^(0.03555·(AD−127))` と導ける (DEC-073、INFERRED)。絶対peakを仮定しなくてもこの比は計算できる。0.711は印刷精度の値で、AD0のレベルは3.17−127×0.711=−87.127dBm0となり、原文の−87.13は丸め値として整合する。端点差90.30/127でstepを再生成して混ぜない。

| AD | peak比 A(AD)/A(127) | レベル dBm0（0.711の印刷値から） |
|---:|---:|---:|
| 0 | 0.000030559764278237326 | −87.127 |
| 1 | 0.00003316652721504354 | −86.416 |
| 63 | 0.0053064001919477495 | −42.334 |
| 126 | 0.9214038020952702 | 2.459 |
| 127 | 1 | 3.17 |

S29 Chapter4の値域/0dB利得と、S28 §8 Eq68の16384×共有合成係数2は、nominal peak32768という候補を支持する。ただしEq68は近似transcoding用であり、直接tone出力のpositive peak32767との処理差・dual配分・位相・丸めを規定しない。**nominal32768を正式製品の確認済み定数とはしない**。§12.7は別のPC参照出力規約としてこのanchorを明示選択する。校正する機器のfull-scale定義を記録してU-013/U-014を検証する。

この一次資料の確認だけでは、コピー一致の単一toneでも正式なPCM/state経路を確定したものではない。別の参照実行規約は§12.7に定義する。ID255のゼロ振幅という規定も、tone後のstate更新を解決しない。

### 11.2 tone構文とFEC保護範囲の関数契約

u0/u1/u2/u3は順に12/12/11/14bit整数。failure候補からtoneを判定せず、trusted information wordsのmarker `(u0>>6)==63` を先に要求する。voice用b2..8を展開してからtoneを解釈しない (DEC-092、S01 Table19/20からの機械的導出)。

`AD=((u0 & 63)<<1)|((u3>>4)&1)`。

`ID1=(u1>>4)&255; ID2=((u1 & 15)<<4)|((u2>>7)&15)`。

`ID3=((u2 & 127)<<1)|((u3>>13)&1); ID4=(u3>>5)&255`。

`padding=u3 & 15`。padding≠0は本書の厳密構文契約でINVALID_PADDINGとする (SPEC_DECISION)。4 copiesが全一致する場合だけIDとvalid/single/dual/zero/invalid区分を返せる。不一致では4値を保持しSPEC_UNRESOLVED(U-013)とする。3対1を含む多数決、tie選択を暗黙に追加しない。これを解決する将来の規則は別procedure IDを必要とする。構文の成功をtone PCM/state経路の成功へ昇格させない。

AD(0)はu3(4)で固定する (DEC-108、CORROBORATED)。S28 Table10はbit4だが、同ページp.21/PDF32の文章はbit5とする不整合がある。S01 Table20とp.75/PDF89の文章はともにbit4で一致する。bit5はID4(0)なので、旧文章へ従うとIDと振幅が衝突する。本書の抽出式/既存fixtureはbit4であり変更しない。一次資料の版ごとの相違を無断で混ぜない。

| field | FEC保護範囲 |
|---|---|
| marker、AD(6..1) | u0→c0 Golay(24,12) |
| ID1全8bit、ID2上位4bit | u1→c1 Golay(23,12)/PN |
| ID2下位4bit、ID3上位7bit | u2→c2、無保護 |
| ID3下位1bit、ID4全8bit、AD(0)、padding | u3→c3、無保護 |

ε0=ε1=0でもAD(0)/ID2下位/ID3/ID4の正しさは証明できない。4 copiesの一致もAD(0)を保護しない。例えばID255/AD127のINFO49 `ff ff ff ff ff f8 00` からp44=u3(4)だけ反転した `ff ff ff ff ff f0 00` は、4 copiesが同じ255のままAD126になり、FEC報告qualityは変わらない。ID255はどちらも振幅0だが、一般single/dualでは未検出のレベル変更になる。copy不一致も投票規則を確定する証拠にはならない。

### 11.3 後発tone検出とhost tone制御の適用境界

S27のTone Frame Generator/Detector説明を追加照合した。公報は旧Half-Rateの72bit生成を参照するが、複数ID/amplitude候補との距離とconfidence・前tone履歴を使う改良検出を説明する。コピー不一致を単純多数決で補う旧規格の訂正文ではない。tone reconstructorがMBEモデルを合成する実施形態も、S01の直接toneの開始位相/dual配分/復帰stateを確定しない (DEC-099)。本書のcoreはS27の追加検出を呼ばず、採用する将来の別profileでは候補集合/閾値/tie/履歴/性能を別に定義する。

S03 Table104 p.81/PDF92ではhost tone indexのDTMF配置がrate0..32と33..61で異なる。rate33のID0x81はDTMF「1」、0x80は「0」。単一tone5..122は31.25Hz刻み。host ampはsigned byteの整数dBm0 (−90..+3)で、wireのAD0..127/.711dB刻みとは別表現である。PKT_TONEGENやTS_ENABLEはchannelを無視する強制toneであり、通常tone frame復号のoracleにしない。PKT_TONERCV=0x53のID/amp報告も量子化ADや位相を直接観測するものではない。ID255/amp−90は「受信toneなし」の報告にも使われるため、報告IDだけでcodec ID255 frameを判定しない (DEC-098)。

## 12. 参照アルゴリズムと関数契約

以下は実行コードでなく処理順を示す疑似コード。未解決条件は成功扱いにしない。§12.7の受理eventについて全経路参照readyはtrue。旧§12.1..12.6の限定profileはその制限を維持し、独立PCM適合はUNVERIFIED (DEC-058/059/067/070/084/085/089/090)。

```text
decode_frame(frame, state, resolved_profile):
    if resolved_profile.id == HR-PUBLIC-ALLFRAMES-v1:
        return decode_allframes(frame, state)  # §12.8、全eventの定義済みcontract
    validate_frame(frame, resolved_profile)
    validate_profile_rule_selection(frame.format, resolved_profile)
    work = copy(state)                  # 途中失敗で部分更新しない
    if frame.missing:
        return unresolved_or_explicit_missing_policy(work)
    if frame.format == INFO49:
        u, quality = import_information_bits(frame)
    else:
        c = inverse_input_order(frame) # S28 Annex HのDIBIT36
        u, quality = perform_fec(c)     # c0→PN→c1→c2,c3
    update_error_estimate(quality, work)
    if quality.detected_failure:
        mark_invalid_with_candidates_only() # candidate u0を有効type判定に使わない
    else:
        classify_marker_first_then_non_tone_b0(u) # §3.1、toneにvoice b0を展開しない
    require_profile_supports_event_and_current_state(work) # §12各profile、不支持事象はここで停止
    if invalid_or_mute_condition:
        params = repeat_previous_parameters(work)
        pcm = specified_repeat_or_mute(params, work)
    else if tone:
        tone = unpack_tone(u)
        pcm = synthesize_tone(tone, work) # U-013解決を要求
    else:
        b = unpack_bits(u)
        pitch = decode_pitch_or_silence(b) # ω,L,Fmicro,type。toneへ呼ばない
        omega, L = pitch.omega, pitch.L
        v = decode_voicing_or_silence(b, pitch, resolved_profile.mapping_policy)
        gamma = decode_gain(b, state.lastVoice)
        G, R, C, H, T = decode_spectral_parameters(b, L)
        Lambda, M = reconstruct_spectrum(T, gamma, v, state.lastVoice)
        E, SE = enhance_spectrum(M, omega)
        E, vbar = resolve_smoothing_by_selected_profile(E, v, quality, SE, resolved_profile)
        pcm = synthesize_audio(omega, L, E, vbar, work)
        if valid_voice: update_lastVoice(gamma, L, Lambda, work)
    update_resolved_synth_and_error_state(work)
    commit(work, state)
    return pcm[0..159], metadata
```

| 関数 | 入力→出力 | 副作用・未確定 |
|---|---|---|
| validate_frame | format/profile/length→status | なし、padding検査 |
| inverse_input_order | bits→c[4] | なし、S28 Annex Hを使う |
| perform_fec | c→u/quality | なし、frame-local PN |
| unpack_bits / unpack_tone | u→b / ID,AD | なし、型を先に判定 |
| decode_pitch | b0/type→PitchResult{ω,L,Fmicro,type} | なし、§6.1 DERIVED_RULE。Fmicroは印刷表から厳密整数、ωの浮動逆算で再生成しない |
| decode_voicing | b1,PitchResult,mapping_policy→v | なし、strictはmixed U-004。明示M500 profileは§6.4で全b1、silenceは全UV |
| decode_gain | b2,lastVoice.γ→γ | なし、後でcommit |
| decode_spectral_parameters | b3..8,L→G,R,C,H,T | なし、PRBA=S28、HOC=§7.2 DERIVED_RULE |
| reconstruct_spectrum | T,γ,lastVoice,v→Λ,M | なし、単位解決必要 |
| enhance/smooth | M,ω,quality,SE,τ→E,vbar | 新参照のE4ZEROは固定、旧subsetの制限とnumeric guardを維持 |
| synthesize_audio | MBEParameters,prevSynth→160 sample | φ/ψ/noise/overlap更新、S29 Eq119/120/125/136 |
| update_state | 有効/無効/type→state | lastVoice/prevSynthを分離。ALLFRAMESは§12.7.7、旧subsetは制限維持 |

### 12.1 制限付きで実装できるPCM経路

プロファイル `TIA-HR-2009-RECONSTRUCTED-v0.13-CLEAN-UNIFORM` (SPEC_DECISION、DEC-064〜068) は本書の全式/全表に加え以下の前提で実行規則が決まる。一般AMBE+2 decoderではなく、一次式の検証用subsetである。公式PCM適合はUNVERIFIED。

1. 初期stateは§10.1の明記値。tone/erasure/missing/不正フレームを含まない新規streamから開始。過去に未定義分岐を通ったstateを持ち込まない。
2. INFO49は上流がerror-freeを明示。CODE72/DIBIT36はc0/c1とも距離0の一意コード語を要求する。無保護bitの正しさは上流前提であり、FECから証明しない。
3. 先に§3.1で分類し、VOICEのb0=0..119かつb1∈{0,1,3,16..31}、またはSILENCEを要求する。TONE_MARKERをb0_voice_layout=124/125という理由でsilenceへ入れない。toneはU-013、erasureはU-012等のSPEC_UNRESOLVEDを返しstateを変更しない。
4. pitchは§6.1の単位導出、HOCは§7.2の逆操作。信頼度INFERREDとprofile IDをtraceへ保持。VUV列mappingを実装せず、uniform行の共通値を全harmonicへ設定する。silenceは全UV。
5. γ/G/R/J/C/H/T/Λ/Mを§7から生成し、§8でE/SEを計算。εT=εR=0なので§8のclean smoothingを適用する。SE、τ=20480、invalid counter=0を保存する。
6. 毎frame、noiseを160進め、全56ψを更新し、φ、U'、uW、sUV/sV/PCMを§9で生成する。noise進行は全Vの場合も行う。previous uWは直前frameのものを使い、全VでのuW=0も保存する。
7. 有効voiceだけlastVoice.{γ,L,Λ}を更新。silenceでは更新しない。prevSynth.{ω,L,v,vbar,M,E}、φ/ψ、noise、uW、SE/τは両者で更新する。Half-Rate合成はharmonic vbarを直接使用し、このsubsetではvbar=v。旧Full-Rate band数Kを逆算する必要はない。
8. 浮動演算はIEEE754 double、整数LCG/PNは厳密整数。出力は§9.4のPCM16契約。全結果を計算した後にstateを一括commitする。

このsubsetでは未定義のε4/τ初期値、mixed帯域割当、tone/PLCを呼ばず、未知値の仮定によって成功させない。任意speech入力への範囲拡張はU-004、特殊入力への拡張はU-010/012/013、DCR入力はU-001を閉じる必要がある。U-014は「コードを書けるか」と別の「独立適合を検証できるか」の障害として扱う。

### 12.2 訂正フレームを含めて実装できるPCM経路

`TIA-HR-2009-RECONSTRUCTED-v0.13-LOWERROR-UNIFORM` は§12.1の型/voice-silence/state/数値契約を引き継ぎ、前提2/5だけを次のように拡張する (DEC-070/071、INFERRED / SPEC_DECISION)。通常音声の任意b1やPLCは対象外。

1. CODE72/DIBIT36では§4のhard-decision nearest Golay復号を行う。c0は最小距離d0≤3の一意語を要求し、そのu0でPNを生成してc1を復号する。c1の距離d1≤3を得る。ε0=d0、ε1=d1とする。detected failure/tieは受理しない。INFO49では上流がε0/ε1（各整数0..3）とfailure=falseを供給するか、明示error-free宣言で両方0とする。
2. 作業state内で `εT=ε0+ε1; Rtest=0.95·state.εR+0.001064·εT`。**εT≤4かつRtest≤0.005** を要求し、b0/b1は§12.1と同じ条件。境界の≤を<へ変更しない。距離は報告訂正数であり、実際の通信路誤り数やunprotected bitの正しさの証明ではない。
3. 受理時はεR=Rtest、VM=∞、vbar=v、τ=20480。γ/Λ/M/enhancement/E/SE/合成/state commitは§12.1と同じ。εRを0へresetしない。初回を含めてτprev/ε4を参照しない。
4. 受理前のquality/type判定で外れたら該当U番号を伴うSPEC_UNRESOLVEDを返し、PCMを出さずstate/frame時刻もcommitしない。次の時刻のframeへ進むことは許可しない。同じframeを解決済み経路で再処理するか、新しいstreamとして明示resetする必要がある (SPEC_DECISION)。拒否frameを飛ばして連続合成したと扱わない。

| 初期εR=0から同じεTが続く場合 | 最後に受理可能なframe数 | 次のRtest / 結果 |
|---:|---:|---|
| 1 | 5 | 6回目0.0056372445675 / U-010 |
| 2 | 2 | 3回目0.00607012 / U-010 |
| 3 | 1 | 2回目0.0062244 / U-010 |
| 4 | 1 | 2回目0.0082992 / U-010 |

初回εT4ではRtest=0.004256で受理でき、その後εT0なら0.0040432へ低下して継続できる。εT0に戻してもεRは残る。訂正frameの音声parameter/PCMは、報告qualityを含む同じ復元bit列のclean結果と既知smoothing域では一致するが、εRのstateは異なる。これはGolayが元の送信語を必ず復元するという主張ではない。

### 12.3 履歴が確定した全有声音の高誤り率経路

`TIA-HR-2009-RECONSTRUCTED-v0.13-TRACKED-ALLV` は§12.1のdouble/合成/atomic commit契約と§4.1.1のhard FECを使用する参照subset (DEC-084..086、FORMULA_DERIVED / SPEC_DECISION)。ここでALLVは**復号したVUV表が全1**という意味で、未知VMを適用した結果が全Vらしい入力という意味ではない。

1. 新規streamを§10.1で初期化し、全frameでb0=0..119、b1∈{0,1,3}を要求する。silence、decoded allUV、mixed b1、erasure、tone、missingは範囲外。最初のframeはεT≤4かつRtest≤.005を要求してτ=20480を確定する。最初からεT5であればU-010で拒否する。未確定τへ任意の初期値を与えない。
2. CODE72/DIBIT36ではFEC-HARD-P23-v1のfailure=false/u0,u1 trustedを要求する。INFO49では§12.2と同じquality入力契約を使用する。ε0,ε1は各0..3、さらに `(ε0≥2 and εT≥6)` を拒否する。従って通過する15組はεT≤5。u2/u3の正しさと実際の送信語回復は、この条件から証明しない。
3. `Rtest=.95·state.εR+.001064·εT` を作業stateで計算し、Rtest≤.096を要求する。Rtest>.096ではmuteのU-012を返し、PCM/state/時刻をcommitしない。equal .096を勝手にmuteへ変更しない。有効voiceなので受理時のinvalid counterは0。
4. γ/Λ/M/enhancement/SEを通常どおり計算し、decoded vとvbarをともに全1とする。VMは**NOT_EVALUATED: ALLV_INVARIANT**としてtraceへ記す (SPEC_DECISION)。未知ε4を0として記録したり、VMを偽の確定値として返したりしない。
5. Rtest≤.005ならτ=20480。それ以外は直前にcommitしたτを使用して `τ=τprev+6000−300εT`。その後AM=ΣE、aM=min(1,τ/AM)、全EをaM倍する。τ/SE/εRを含む全stateを受理時だけ保存する。既知履歴ではτ≥20480が成立するが、長時間累積を含む非有限数値はNUMERIC_INVALIDとし、独自clampを追加しない。
6. noiseは全Vでも160進め、全56ψ、φ、uW、prevSynthとlastVoiceを§12.1どおり更新する。過去のUVがある初期prevSynthとの遷移も通常式で処理する。拒否frameを飛ばせないという§12.2の時刻契約を引き継ぐ。別subsetへ切り替える場合も初期化済み全stateと時刻連続性の契約を明示する。

clean全V初frameの後にεT5を繰り返すfixtureでは、1回目R=.00532/τ24980、45回目R=.09581955665657337/τ222980まで受理可能。46回目Rtest=.09634857882374469はmute域なので拒否し、保存τは222980のまま。τを20480へ固定すると本書のEq115を実行したことにならない。合成結果が同じかはAMの値に依存する。数値検査の詳細はTEST_PLAN §4.3。この追加は全V経路のcoding readinessを拡張するが、独立PCM一致、任意音声、全入力対応を証明しない。

### 12.4 閾値候補の一致を要求する履歴追跡経路

`TIA-HR-2009-RECONSTRUCTED-v0.13-TRACKED-UNIFORM` は§12.1のdouble/数値/入力/時刻/atomic commit契約を引き継ぐ (DEC-089..091、FORMULA_DERIVED / SPEC_DECISION)。§12.3のdecoded allV不変性を含み、decoded allUVとsilenceを条件付きで追加する。一般mixed b1は受理しない。

1. 新規streamを§10.1で初期化し、最初のframeにεT≤4/Rtest≤.005を要求してτ=20480を確定する。全frameで§3.1のVOICEのb0=0..119かつb1∈{0,1,3,16..31}、またはSILENCEを要求する。toneのb0_voice_layoutをsilence条件に使わない。erasure/tone/missing/未定義過去stateは拒否する。
2. quality/FECは§12.3と同じ15組/T≤5/trusted契約。Rtest=.95·state.εR+.001064Tを作業stateで計算し、Rtest>.096をU-012で拒否する。silenceも同じquality/R/τを処理し、invalid counterを0にする。
3. raw vから通常のγ/Λ/M/enhancement/SEを計算し、§8.2のVM集合と全harmonicの候補一致でvbarを得る。全VならVM数値を未評価と記せる。known VMでは値、未定義分岐ではA/B/VMlo/VMhiと一致判定をtraceする。1 harmonicでも中間区間ならU-010でframe全体を拒否し、EやSEだけを部分保存しない。
4. τはRtest≤.005なら20480、その他τprev+6000−300T。AM=ΣE、aM=min(1,τ/AM)で全Eをscaleする。これはvbar決定の**後**。τ≥20480、0<aM≤1の既知履歴を維持する。非有限数値に独自clampを追加しない。
5. 現/前vbarで§9を合成し、noise160進行、全56ψ、φ、uW、prevSynth.{v,vbar,M,E}、SE/τ/εRを通常更新。有効voiceだけlastVoiceを更新しsilenceでは保持する。raw vとvbarを別保存し、次frameの遷移でraw vへ戻さない。全検査の成功後だけstate/時刻をcommitする。拒否frameは同じ時刻で解決するか新規streamとしてresetし、飛ばさない。

具体的な全UV連続入力として、INFO49 `08 00 00 00 00 00 00` を反復する列はb0=0/b1=16、L=9、γ_t=−4(1−2^−t)。TはTEST_PLAN §5.1の固定値でrange(T)<3.489。初期range(Λ)=0、同じLなのでrange(Λ_t)≤(3.489/.35)(1−.65^t)、mean Λ_t=γ_t−.5log2(9)。4·.5^t≤(3.489/.35)·.65^tから、全t≥1でmax Λ≤4.383608927851。UV係数.2046/sqrt(ω)<.366、enhancementの共通energy scale≤2かつweight≤1.2より、magnitude smoothing前の全E<18.324。一方、全SE≥10000とEq112の有限候補はVM≥44.71460611478088 (AはR≤.0125で最小44.72089315333158、Bは44.71460611478088)。従ってこの列のvbarは常に全UVで、未知ε4によらない (DEC-091、保守的FORMULA_DERIVED上界)。AM<9×18.324<20480でaM=1でもある。

この入力をclean初frameで開始し、その後quality=(3,2)を繰り返す場合、§12.3と同じR/τ履歴で45回目まで受理し46回目をmute未解決として拒否する。対応CODE72はclean `08 03 da b0 5c 62 00 00 00`、c0低3bit/c1低2bitへ反転したT5入力 `08 03 dd b0 5c 64 00 00 00`。これは数学的に作成したbit/parameter fixtureで、公式PCMの観測値ではない。任意allUV/silenceが必ず候補一致するという主張ではなく、一般入力は毎frame/各harmonicを検査する。

### 12.5 mixedを含む通常音声の公開資料参照経路

`HR-PUBLIC-500HZ-v1` は§6.4のmappingを明示選択する再構築profile (DEC-110..112、INFERRED / SPEC_DECISION)。本書の表/bit/FEC/単位/HOC/合成/state/PCM契約を使い、通常VOICE全b1を受理できる。公式TIA corrigendum/認証済み製品profileの名称ではない。

1. callerは `profile_id=HR-PUBLIC-500HZ-v1; mapping_policy_id=M500-CENTER-v1` を指定する。metadataへsource S01/S02/S28/S29、mappingのINFERRED、TIA/product interoperabilityのUNVERIFIEDを保存する。profile指定なしで従来strict subsetを拡張しない。
2. §10.1から新規streamを開始し、§3.1のVOICE (b0=0..119、b1=0..31) またはSILENCEだけを扱う。TONE_MARKER/erasure/missing/未定義過去stateは対象外。拒否時は全state/時刻を不変にし、該当U番号を返す。
3. FEC/INFO49のfield契約は§12.2、valid qualityは§12.3の15組/T≤5を使用する。CODE72/DIBIT36はFEC-HARD-P23-v1でtrusted/failure=falseを要求し、無保護bitの正しさは上流前提。**最初のframeはT≤4かつRtest≤.005** を要求してτを既知にする。以降はRtest≤.096を要求し、>.096はU-012。error-free連続入力は常にT=R=0で通る。
4. VOICEのf/Lは附録Dから得る。各lに§6.4の厳密整数mappingを適用してraw vを展開し、γ/PRBA/HOC/T/Λ/M/enhancementを通常式で計算する。SILENCEはω=2π/32/L14/v=全UVとし、通常の符号化spectrumを読む。b1をreservedとして無視/erasure化しない。
5. enhancement/現SEから§8.2のVM集合を評価する。低errorではVM∞/vbar=v、R>.0125ではBだけ、その他は全候補の各harmonic判定一致を要求する。raw Vは常にbar V、raw UVの中間区間はU-010で全frameを拒否する。未知ε4の値を作らず、集合/一致判定をtraceする。τはR≤.005なら20480、その他既知τprev+6000−300T。AMからaMを適用して最終Eを保存し、現/前vbar、位相、160ずつ進むnoise、U'、uW、OLA、voiced合成を§9で実行する。mixedだからphase/noiseを省略しない。
6. 有効VOICEだけlastVoice.{γ,L,Λ}を更新し、SILENCEでは保持する。prevSynth/raw v/vbar/最終E/φ/ψ/noise/uW/SE/τ/εR/時刻は両者で更新し、成功後に一括commitする。double/丸めは§12.1/9.4を使う。

このprofileでは通常音声全b1の列選択の実装判断が残らず、error-free/既知低errorは連続して受理できる。初回を低errorで始めた後は、値が一意になる高error分岐も受理できる。型・品質・候補一致が条件を外れたときは拒否まで一意である。§8.1の有限値/分母保証は任意raw V/UV patternのM>0と全pitch範囲からの導出なので、この通常mixed/double経路にも適用できる。実装・PCM生成・独立機器比較を今回行ったという意味ではない。TEST_PLAN §3.3にmixedのparameter-only fixtureを固定する。

### 12.6 第三者参考の選択を固定した通常音声の拡張参照

`HR-PUBLIC-E4ZERO-v1` (DEC-129) は§12.5の一次資料由来bit/table/復元/合成/stateを基礎に、S49で確認した **ε4役=0 / τ初期20480** を参照解釈として明示採用する。2選択のconfidenceはTHIRD_PARTY_ONLY / SPEC_DECISION、mapping M500はINFERREDを保持する。mbelibのコード・誤り報告・silence/default model・RNG・PCM丸めを丸ごと採用するprofileではない。TIAの正式訂正または製品互換認証を意味しない。

**受理規則と実行手順**:

1. callerはprofile IDと `mapping=M500-CENTER-v1`、`smoothing=E4ZERO-v1`、`initial_tau=20480` を明示する。新規streamの初期stateは§10.1、τだけ既知20480に置換する。SOURCE/SPEC_DECISIONのconfidenceとrule IDをmetadataに保存する。旧§12.1..12.5を暗黙に変更しない。
2. 72bitはFEC-HARD-P23-v1、49bitは本書INFO49と上流の本書quality契約を使う。failure=falseでε0/ε1各0..3、(3,3)を除く15組、T≤5。INFO49だけからqualityを推定しない。添付mbelib c0_err/total_errはこのqualityではない。
3. marker優先分類後、VOICE b0=0..119/b1=0..31またはSILENCEのみ受理する。TONE、ERASURE、missing、quality-invalid、未定義過去stateはSPEC_UNRESOLVEDを返し、全state/時刻を不変にする。INPUT_INVALID/NUMERIC_INVALIDもatomic reject。拒否frameを飛ばして同じstreamを続けない。
4. `Rcur=.95*Rprev+.001064*T` を計算し、Rcur≤.096を要求する。Rcur>.096はU-012でreject。初回T5/Rcur=.00532も受理可能になり、初回低errorの追加制限はない。
5. 通常のγ/PRBA/HOC/Λ/Mとenhancement後E/現SEを一次式で計算する。raw vはVOICEならM500、SILENCEなら全UV/ω=2π/32/L14。raw vとvbarを別配列にする。
6. VMは **Rcur≤.005かつT≤4なら∞、それ以外でRcur≤.0125なら45.255·SE^.375/exp(277.26·Rcur)、Rcur>.0125なら1.414·SE^.375**。ε4役0により有限候補を一つへ選んだ。本書§8.2の候補一致検査をこのprofileでは呼ばない。各lで `vbar_l=1` if raw v_l=1 or E_l>VM、その他0。等値E=VMでraw UVをVにしない。
7. `τ=20480` if Rcur≤.005 (valid T≤5なので共用T≤6条件を満たす)、その他 `τ=τprev+6000−300T`。AM=ΣEをmagnitude smoothing前に計算し、AM>τならEをτ/AM倍、その他そのまま。τは厳密整数を保持し、有限幅実装ではuint64を推奨する。overflowはNUMERIC_INVALIDでatomic reject、任意clampはしない。
8. §9のvbar/最終Eで合成。全56ψ、φ、noise160step、UV filter/OLA、prevSynth/E/uW/SE/τ/Rcurは毎accepted frame更新。有効VOICEだけlastVoice.{γ,L,Λ}を更新し、SILENCEは保持。PCM16はdouble→ties-away→sat16LE。全結果を検査後に一括commitする。

これにより、**全通常b1、全15 valid quality、初回T5、閾値内のUV/mixed入力を含む正常VOICE/SILENCE列**の実行判断を固定できる。受理R≤.096/正常数値という境界は維持する。高誤りでinvalidになったframe、mute、tone、missingの全状態遷移はこのprofileに含めない。

AMBIG-E4 (§8.3) のclean→T5列は、このprofileではA分岐を選び、2frame目vbarのVはl3だけと一意になる。τ=24980。これは第三者を根拠とする参照選択を、既存一次式へ接続した結果であり、DVSI観測値ではない。独立PCM検証はまだ未実施。

### 12.7 全フレーム経路を定義したPC参照契約

**profile=`HR-PUBLIC-ALLFRAMES-v1`** (DEC-134..139)。対象は§1の3600×2450、72/49bit、20ms、8kHz mono PCM。本profileは§12.6のnormal処理に、反復・ミュート・明示欠落・tone・復帰の実行規約を追加する。受理した各20ms事象は160sampleを出し、次状態を一意に定める。構造不正・数値失敗はエラー/状態不変となる。

これは**根拠付きのPC参照契約**であり、未確認のTIA/DVSI内部値を発見したとの主張ではない。規格が明記しない自由度は下表の出典/推論/選択を明示して固定する。原資料のUNKNOWN/製品一致UNVERIFIEDは別の監査項目として残す。既存subset/profileを無断変更せず、streamの開始/reset時にこのIDを選択する。独立decoderコードはまだ作成していない。

#### 12.7.1 採用規則と根拠

| rule ID | 固定する処理 | 根拠 / confidence |
|---|---|---|
| E4ZERO-v1 / M500-CENTER-v1 | normalのε4役0/τ初期20480、500Hz割当 | §12.6/6.4、S49の明示選択THIRD_PARTY_ONLY、mapping INFERRED |
| REPEAT-CACHED-MODEL-v1 | prevSynthのω/L/raw v/raw M/最終E/vbarを使い、再合成。enhancement/VM/AMを再実行しない | S01 §14.6/S28 §5.6のモデル反復はCONFIRMED。post-smoothing E/vbar/SE/τの保持は保存済みモデルを反復するINFERRED / SPEC_DECISION |
| MUTE-BYPASS-HOLD-v1 | 一次のR>.096またはinvalid run4でミュート。voice合成をbypass、speech stateを保持し、専用comfort RNGだけ進める | 条件/bypass/[-5,5]はS01 §14.7/S28 §5.7 CONFIRMED。全speech state保持はbypassの明示解釈/参照選択 |
| MISSING-ERASURE-HOLD-R-v1 | 外部の20ms欠落を反復対象にし、品質観測がないためRを保持 | §10.3でmissingは外部事象。測定値を発明せず観測stateを保持する本書input/service契約SPEC_DECISION。DVSI LOST commandの模倣ではない |
| COMFORT-J48-SEED1-v1 | decoderごとの48bit LCG、seed1、24bit一様値を[-5,5)へ写像 | S49のJava型generator/seed1使用とS50の正式algorithm。generator選択THIRD_PARTY_ONLY / SPEC_DECISION、振幅区間は一次 |
| TONE-PROTECTED-ID1-v1 | trusted u1のcopy1を採用、他copyは比較/warning。採用IDがinvalidならerasure | copy1全体がGolay保護される§11.2、S49のID1使用/実測。優先規則THIRD_PARTY_ONLY / SPEC_DECISION、標準投票の確定ではない |
| TONE-NOMINAL16-LOG-v1 | 本書PCM16のnominal full scale32768へAD127を対応させ、一次の対数相対振幅を適用 | S01 p.75の最大正弦入力、S29 Chapter4の0dB/16bit基準、§11.1のnominal導出。整数anchorはINFERRED / SPEC_DECISION、正式な機器peak値ではない |
| TONE-HALF-DUAL-v1 | dualは各成分のpeakを全体Aの1/2とする | S49のequal 1/2 renderer。THIRD_PARTY_ONLY / SPEC_DECISION、一次のdual配分は未確認 |
| TONE-PHASE32000-HOLD-v1 | phase初期0、toneだけで進め、非tone中は保持。正確な周波数を整数位相格子へ写像 | S49のphase保存とID65の復帰実測、全周波数表からの整数導出。phase conventionは参照選択、格子はFORMULA_DERIVED |

nominal scale/dual配分/phase/ID1優先を単にCONFIRMEDへ変えない。S51のdBm0説明は最大正弦レベルの文脈を補強するが、TIAの直接tone出力に整数32768を指定する追加errataではない。既存§11.1で留保した正式peakは、このprofileの出力規約とは別である。

#### 12.7.2 inputとstateの完全な契約

入力eventは `RECEIVED` または `MISSING_20MS`。RECEIVEDはCODE72/DIBIT36の9byte、INFO49の7byte、または§2.1等の明示adapterを使う。INFO49はε0=0..4/ε1=0..3とfailure flagを供給するか、明示error-free宣言が必要。mbelibのinformation変更数をこのqualityへ代入しない。MISSINGはbits/qualityを持たず、遅いpacketを自動でmissingへ変換しない。quality modeはHARD_REPORTまたはDECLARED_CLEANの排他的な選択で、矛盾した二重宣言はINPUT_INVALIDとする。

§10.1のstateに次を加える/上書きする:

| field | 初期値 / 型 | 使用規則 |
|---|---|---|
| τ | 20480 / 厳密非負整数、uint64推奨 | E4ZEROのnormal時だけ更新 |
| invalid_run | 0 / 0..4 | invalid/missingでmin(old+1,4)、意味上validなreceivedで0。mute時に自動resetしない |
| comfort_seed48 | `1 XOR 0x5DEECE66D` =25214903916 / uint64下位48bit | MUTED出力でのみ進める。decoder間で共有しない |
| tone_phase1/2 | 0/0 / uint16、0..31999 | 非zero toneの使用成分だけ更新 |
| frame_index / sample_position | 0 / uint64 | accepted eventで+1/+160、error時不変 |
| profile/rule set | このprofile IDと上表の全rule ID | stream途中の暗黙切替は禁止 |

同一decoder instanceへのcallはchronologicalに逐次実行する。複数instanceはmutable stateを共有しない。work copyは全mutable配列を独立させ、失敗した計算がold stateへ漏れないようにする。

lastVoiceとprevSynthは別物。lastVoice初期γ0/L15/Λ全1、prevSynth初期ω.02985π/L30/raw M全1/最終E全0/v/vbar全UV、φ/ψ/uW初期0、voice noise初期3147、SE75000/R0は§10.1から維持する。Half-Rate合成で使わないlegacy Kは初期10のまま保持する参照契約であり、別のFull-Rate band処理を呼ばない。tone生成でspeech modelを上書きしない。

length、binary/byte範囲、packed INFO49末尾7padding、qualityの型/範囲、profile/state整合性、整数overflowを検査する。外側の構造不正はINPUT_INVALID、非有限値/数値失敗はNUMERIC_INVALID。どちらもPCMなし・全state/時刻不変。tone payload内u3低4padding≠0は、受信した不正codec frameとして後述のINVALID_TONE_SYNTAX→反復へ送る (このprofileのSPEC_DECISION)。

#### 12.7.3 品質、分類、処理の優先順位

1. work=stateの独立copyを作る。RECEIVEDではhard FEC/上流qualityを検査し、`T=ε0+ε1; Rnew=.95*Rold+.001064*T`。MISSINGではT=NOT_OBSERVED、Rnew=Roldとし、0を観測したかのように記録しない。
2. failure、ε0≥4、(ε0≥2かつT≥6)はINVALID_FEC。candidate u/b/markerは診断だけで、type/予測へ使わない。quality-validなら§3.1のmarker優先分類。nonmarker b0=120..123はERASURE、126..127はINVALID_TONE_MARKER。いずれもinvalid。
3. quality-valid markerではAD/4 copies/paddingを読む。padding不正はINVALID_TONE_SYNTAX。正常paddingではcopy1を選び、不一致をmetadataへ残す。ID5..122/128..163はTONE、255はZERO_TONE、他はINVALID_TONE_ID。invalid IDはerasureと同じ扱い。VOICE/SILENCE/TONE/ZERO_TONEを意味上validとする。
4. invalidまたはMISSINGならinvalid_run=min(old+1,4)、意味上valid receivedなら0。valid toneはinvalid連続列を断つ。これは本書の連続event契約で、Full-Rate判定値を流用しない。
5. **Rnew>.096またはinvalid_run=4ならMUTED**。それ以外でinvalid/missingならREPEAT。残りをVOICE/SILENCE/TONE/ZERO_TONEへ送る。global mutingはtone rendererにも先行するので、high-RのZERO_TONE入力がMUTED雑音を出す場合、statusと理由を明記する。ZERO_TONE rendererそのものの出力は常に0。
6. actionごとの下記処理、PCM変換、finite/overflow検査（frame_index+1/sample_position+160の容量を含む）を完了してからcommit。計算途中のfailureでR/counter/RNGだけを先行保存しない。

#### 12.7.4 反復・ミュート・復帰

REPEATでは保存済みprevSynthのraw M/最終E/raw v/vbar/ω/Lをそのまま現モデルとして使う。raw bits、γ/PRBA/HOC/Λを読み直さず、enhancement/VM/AMを二重適用しない。SE/τ/lastVoiceは保持する。§9のspeech合成は通常どおり実行し、全56ψ、必要φ、voice noise160step、uW/OLAを更新する。過去PCM160sampleのコピーではない。モデルは同じでも位相/noiseが進むので波形は同じでなくてよい。

MUTEDでは反復モデルへの更新は論理的にoldモデルのcopyであり、speech合成を実行しない。lastVoice/prevSynth/SE/τ/φ/ψ/voice RNG/uW/tone phaseを保持する。comfort generatorだけから160sampleを出す。invalid runの上限4は連続invalidのmute述語を維持する保存形式で、4回目にモデルやRをresetしない。

復帰するreceived frameでもR更新/分類/優先判定を先に行う。意味上validならcounterは0になるが、Rnew>.096ならまだMUTED。Rnew≤.096でVOICE/SILENCEへ戻れば、保存lastVoiceによる通常予測と保存prevSynthによる合成遷移を行う。tone/muteを挟んだからという理由でseed、位相、gainを自動resetしない。明示resetだけ全初期化する。

MISSING_20MSはこの同じ反復/mute経路を通り、初期stateからのlossも決定できる。最初の3 lossはE0の初期モデルを再合成し、4番目以降はcomfort。Rは観測が戻るまで保持。DVSIのpacket無送信、LOST/CNI制御をこのeventの観測値と見なさない。

#### 12.7.5 comfort noiseの再現規則

S50の48bit LCGを用いる。各MUTED sampleで `q=(q*0x5DEECE66D+0xB) mod 2^48`、`r24=q>>24`、浮動sample `c=10*r24/2^24−5`。これを§9.4でPCM16化する。24bit一様格子の範囲は[-5,5)で、一次の区間内にある。有限generatorの選択は参照契約で、DVSIのcomfort seedの確認ではない。

整数演算はexact。C/C++ではunsigned64の乗算wrap後に下位48bit maskを取れば同じ結果になり、signed overflowを使わない。normal/REPEAT/TONEではこのgeneratorを消費しない。voice LCGと独立のdecoder-local stateで、時刻、スレッド順、他decoderに依存しない。

#### 12.7.6 tone波形・位相・復帰

このprofileの出力校正は `A(AD)=32768*10^(.03555*(AD−127))`。一次の0.711dB/stepを保持し、AD127を本書nominal16bit full scaleへ対応させる**出力規約**として固定する。機器の正式peakを発見したという意味ではない。linear AD/127やneoの×7/soft-clip値を混ぜない。最後に共通sat16でpositive peak32767、negative peak−32768となり得る。

各componentの位相Pは0..31999。sample nで `sin(2πP/32000)` を使い、そのsampleの後にPを更新する。single IDkではstep=125*k、dualは附録Kの周波数Hzからstep_i=4*f_i、`P=(P+step) mod32000`。単一f=k*31.25/8kと全36 dual行がこの格子でexactに表現できる。周波数変更でもPをresetしない。

- single: `s=A*sin(2πP1/32000)`、P1だけ進める。
- dual: `s=(A/2)*(sin(2πP1/32000)+sin(2πP2/32000))`、両Pを進める。
- ZERO_TONE: 160sampleすべて0、ADを無視しP1/P2を保持。

tone以外のeventではtone位相を保持する。使用していないP2も保持する。全tone actionではlastVoice/prevSynth/SE/τ/φ/ψ/voice RNG/uW/comfort RNGを保持する。R/counter/時刻は§12.7.3の規則で更新する。音声へ戻ると最後に保存したspeech状態を使い、toneの正弦波をspeech OLAバッファへ入れない。

#### 12.7.7 全状態更新表

「保持」はprevious値をbit上そのまま残す。「更新」は定義式/branchを計算して保存。「時刻」は+1 frame/+160sample。

| action | lastVoice | prevSynthモデル | SE/τ | speech φ/ψ・voice RNG・uW | tone P1/P2 | comfort q | R/counter | 時刻 |
|---|---|---|---|---|---|---|---|---|
| VOICE | 更新 | 更新 | 更新 | 更新 | 保持 | 保持 | 更新 | 更新 |
| SILENCE | 保持 | 更新 | 更新 | 更新 | 保持 | 保持 | 更新 | 更新 |
| REPEAT | 保持 | 同じモデル保持 | 保持 | 更新 | 保持 | 保持 | 更新/欠落R保持 | 更新 |
| MUTED | 保持 | 同じモデル保持 | 保持 | 保持 | 保持 | 160step更新 | 更新/欠落R保持 | 更新 |
| TONE | 保持 | 保持 | 保持 | 保持 | 使用成分更新 | 保持 | 更新 | 更新 |
| ZERO_TONE | 保持 | 保持 | 保持 | 保持 | 保持 | 保持 | 更新 | 更新 |
| INPUT_INVALID / NUMERIC_INVALID | 保持 | 保持 | 保持 | 保持 | 保持 | 保持 | 保持 | 保持 |

metadataにはprofile/rule ID、wire/candidate type、action、reason、quality origin、ε0/ε1/TまたはNOT_OBSERVED、R、counter、copy値/不一致、信頼度、消費sample数を付ける。candidateが偶然VOICEでもFEC-failure actionを変更しない。

これで本profileの全accepted eventについて実行時にUNKNOWNへ問い合わせる分岐をなくした。**完成したのは選択と出典を明示したPC参照契約**。TIA未記載事項の正式意味、全DVSI/DCR製品との互換性、独立実装の合格はUNVERIFIEDで、別の完成条件として残る。

### 12.8 全経路dispatcherの疑似コード

以下は§12.7の処理順の要約。各helperの式/更新範囲は同節と§4/7/8/9に定義済みで、未知値へのfallbackを含まない。

```text
decode_allframes(event, state):
    validate_envelope_quality_and_profile(event, state)
    work = copy(state)
    if event.kind == MISSING_20MS:
        wire_type = MISSING
        quality = NOT_OBSERVED
        Rnew = state.R
        invalid = true
    else:
        u, quality = normalize_and_fec_or_import(event)
        Rnew = .95*state.R + .001064*(quality.e0+quality.e1)
        if quality_failure_or_invalid_pair(quality):
            wire_type = UNTRUSTED_FEC
            invalid = true
        else:
            wire_type, fields = classify_marker_first_and_validate_payload(u)
            # marker: padding/AD/4 copies -> ID1 selection -> valid/zero/invalid ID
            # nonmarker: VOICE / SILENCE / ERASURE / INVALID_TONE_MARKER
            invalid = is_invalid_codec_type(wire_type)
    run = min(state.invalid_run+1, 4) if invalid else 0
    if Rnew > .096 or run == 4:
        action = MUTED
        pcm_float = comfort_J48_160(work.comfort_seed48)
    else if invalid:
        action = REPEAT
        pcm_float = synthesize_cached_model_and_advance_speech(work)
    else if wire_type == VOICE or wire_type == SILENCE:
        action = wire_type
        params = normal_E4ZERO_with_given_R_and_quality(fields, Rnew, quality, work)
        pcm_float = synthesize_audio_and_advance_speech(params, work)
        if wire_type == VOICE:
            update_lastVoice(params, work)
        save_current_model_SE_tau(params, work)
    else:
        action = wire_type  # TONE or ZERO_TONE
        pcm_float = nominal16_log_tone_160_and_advance_tone(fields, work)
    pcm16 = round_ties_away_saturate_s16le(pcm_float)
    validate_finite_output_and_integer_capacity(work)
    work.R = Rnew
    work.invalid_run = run
    work.frame_index += 1
    work.sample_position += 160
    commit(work, state)
    return pcm16, metadata(action, wire_type, quality, rules, confidence)
```

normal helperは共通の§7/8/9とE4ZEROの式を使い、旧限定profileのevent gate/first-frame制限を呼ばない。stateのprofile IDはALLFRAMESのまま。与えたRnewを使い、Rを二重更新しない。MUTED/REPEAT/TONE helperもR/counter/時刻を独自resetしない。frameの長さ不正や数値失敗で160sampleを捏造せず、error/no commitを返す。

## 13. PC参照とESP32-S3への設計情報

PCはdoubleの実数中間値、bit/FEC/LCGは厳密整数で開始する (SPEC_DECISION)。固定小数点化より先に中間値の一致を確認する。ESP32-S3はdual-core LX7、single-precision FPU、512 KB SRAMを持つ。[Espressif Datasheet v2.2](https://www.espressif.com/sites/default/files/documentation/esp32-s3_datasheet_en.pdf) p.3〜4/§4.1.1 (S09、CONFIRMED)。この情報は20 ms処理の達成を保証しない。

数値table実データ (推計 INFERRED、DEC-060): PRBA24=512×3、PRBA58=128×4、HOC=(32+16+16+8)×4で計2336実数。gain32、pitch120、wR221を加えると2709実数。float32なら10,836 byte、doubleなら21,672 byte。wSは区分式で生成可能。さらにpitch L120×uint8=120、VUVをbit maskにすると32、BLOCKS48×4 uint8=192、G23/G24の各12uint32=96、interleave72uint8=72 byte（訂正が確定した場合）等。構造体padding/FFT twiddle/library scratch/firmwareは含まない。

作業領域の例: 256 complex float=2048 byte、現在/前noise-transformバッファ各256 float=1024 byte、PCM160 float=640 byte、harmonic配列56 float=224 byte/本。配列の再利用により量は変わるため合計RAMとstack上限はUNKNOWN。大配列は永続workspaceへ配置し、stack高水位は後の実装で測定する。

計算量: 8点IDCT、4個の最大17点IDCT（単純法ΣJ_i²≤804をblock表全行から検査）、256 FFT/IFFT各O(256log2 256)、voiced synthesis O(160L)で最大8960 harmonic-sample/frame。noiseは160新sample/frame。頻繁なcos/exp/sqrt/log2がある。厳密LCG/FEC/bit操作は整数化済み、table read・DCT・magnitude・phaseは浮動小数、FFTやcos recurrenceの固定小数点化はOPTIONAL移植段階。誤差の許容値は測定前に規定し、最適化による別アルゴリズム化を避ける。

20 msがframe時間、deadlineは入出力buffer/RTOS設計次第。ESP32での処理時間、peak stack、CPU余裕は未測定。候補予算16 ms/frame等を設ける場合もSPEC_DECISIONとして記録する。位相長時間累積の精度、FPU precision差、fast-mathによるNaN/丸めの変化を試験する。

### 13.1 独立測定の具体的なhost境界

TEST_PLAN §7.2..7.4はS03公開packet protocolから、製品/release記録、INIT→RATE順、16bit linear/0dB設定、header/length/XOR parity、CHAND/SAMPLES/CMODE、PCM byte order、tone/status採取を定義する (DEC-094..098)。測定用パケットの仕様であり、今回ハードウェアに送信したものではない。

Rate33は3600/2450/1150、Rate34は2450/2450/0 (S03 Table119)。Rate34を使えばFEC内部分岐を含まない観測候補を作れるが、同じspeech rateというだけで全synthesis/state同一とは証明しない。S03のCHANDは感度順のpacked data/末尾LSB0を説明する一方、c0..3の各bitとTIA Annex Hの全対応を掲載していない。**CHANDを本書CODE72/DIBIT36/INFO49へ接続するadapter mappingはUNVERIFIED**。実機encoderのchannel出力と独立FEC/構文照合で校正し、照合前の人工入力はpacket envelope候補として記録する。U-014は未解決のまま、存在しないbit対測定をgolden値として作らない (DEC-096/097)。

S43 EP1748425B1のSpeech decoding本文も追加照合した。decoderの逆量子化と共有合成は記すが、mixed harmonic列割当/ε4/tone復帰の具体的な正式訂正を取得できなかった (DEC-100)。題名や公報の登録だけから不足を解決済みと判定しない。

### 13.2 別版マニュアルによるhost定義の照合

S44 AMBE-3000R v2.5/2022-01のTable108 p.80/PDF91はSAMPLES=0x03、Table113 p.84/PDF95の具体例も0x03/0xA1を使用する。S45 AMBE-4020 v2.6/2021-10 p.93/PDF104もPKT_SAMPLES=0x03を明記する。従って本書のAMBE-3000F測定referenceでは、S03 Table109の**0x03を採用する根拠をCORROBORATED / SPEC_DECISIONへ更新**する (DEC-101)。S03/S44のsummary tableにある0x30との差は消さず、メーカー正式errataの発見・実機受理を意味しない。

channel0=0x40はS03 Table33でdataなしとされる。S44 Table113の印刷packetをbyte単位で検算すると、bodyは `40 | 01 38 | data[7] | 03 A1 | 02 0000`、長さ1+2+7+2+3=15で印刷header0x000Fと一致する。本文説明は0x40の後にchannel番号0x00があると述べるが、掲載byte列にその0x00はなく、追加すれば長さ16になる。referenceは**0x40を1byte/no data**として扱う。S03/S44のfield一覧の「2bytes」や例の文章へ合わせて架空byteを挿入しない (DEC-102、layout CONFIRMED/整合性FORMULA_DERIVED)。§7.2の測定packetはdefault channel0を使いfieldを省略する方針も維持する。

| host層 | この調査で確認した相違 | 本書測定への適用 |
|---|---|---|
| AMBE-3000F / S03 | channel input CMODE=0x02、強制tone/TONE reportingは別field | TEST_PLAN §7.2..7.4の対象 |
| AMBE-3000R / S44 | CMODE=0x02、強制toneのTONE=0x08 | SAMPLES/channel0校正の追加証拠。Fのtone commandを移植しない |
| AMBE-4020 / S45 | channel input DCONTROL=0x06、PKT_SAMPLES=0x03 | 別host profile。0x02をdecoder controlと扱わない |
| USB-30xx / S46 | 通常packet interfaceはAMBE-3000と同じと記載。RCはrate converter/repeaterを追加 | 製品/RC有無を記録し、RC処理中の応答をPCMと解釈しない |

S45 Table70 p.104/PDF115はSAMPLES/DCONTROLのfield確認には使えるが、表示headerのbody長0x0010=16に対して掲載byte数は14しかない。省略field・parityなのかlength誤植なのかはUNKNOWN。この例を完成済みtransport fixtureとして転用しない。SAMPLESのp.93の明示定義とは別の資料不整合として記録する (DEC-103)。

S46 USB-30xx v2.6/2023-09 §5.1 p.37/PDF49にはRC repeaterのFEC decode-only/encode-onlyという利用形態がある。この経路で**parameterを再量子化しないbit境界の独立照合**を行える可能性があるが、具体的mode選択・CHAND/TIA bit対応・failure処理の観測は未取得。rate converterはMBE復元後に再量子化するため、単なるRate33→34変換をFEC除去だけのoracleにしない (DEC-104)。§5.3のFrame Analyzerはcorrupt frameをerasureへ差し替える機能で、harmonic vやSE/τをhostへdumpするAPIとは確認できない。名称からU-004/010の直接parameter観測ができると断定しない (DEC-105)。

これらはhost/reference測定の根拠を補強する。raw mixed b1の列割当、tone/PLC内部state、独立PCM適合の解決件数は増えていない。今回追加資料からも正式なmixed map訂正を取得できず、任意speechの受理範囲は§12.1..12.4のままである。

## 14. 法的出典・検証・完成条件

特許の技術開示と権利状態を分ける。S02は主要なHalf-Rate開示で、2026-10-09にGoogle PatentsのActive/調整後期限2028-05-20を再確認した。登録公報の表紙に1876日の期限調整があり、出願日+20年+1876日の算術と整合する。日本の対応出願S20（特願2004-101889／特開2004-310088）にはA02拒絶査定、効力日2010-07-02の記録がある（イベント欄の日付は2010-07-05）。同ページのPending表示は不整合として記録し、拒絶の確定・後続経過は未確認とする。詳細と直接出典は[SOURCES §2.1](SOURCES.md#21-s02米国の調整後期限とs20日本の拒絶査定2026-10-09確認)、残件はU-015。米国の現在の法的存続も公的登録簿未照合でUNVERIFIED。後発のUS12462814B2、US20250336405A1もFEC/voicing改善を記述する。これらを本書coreへ組み込んでいない。技術の公開、標準準拠、満了、実施許諾は別事項で、包括的な権利非侵害判断は行っていない。

一次資料由来のcore式・tableを維持し、第三者の表やコードを転記していない。版0.11のユーザー指示でmbelib-neoの該当source/APIを比較資料として調べ、THIRD_PARTY_ONLYの実装選択を§14.4/TEST_PLAN §7.9へ記録した。公式既知PCM vectorは未取得。第三者基準の再現と、独立実装/公式適合を分ける。

一般decoderの実装仕様にするには、mixed V/UVのU-004、特殊入力のU-010/012/013を閉じる。DCRを含める場合はU-001も必要。U-014の独立input/parameter/PCM vectorは適合検証の条件で、§12.1 subsetのコーディング着手とは分ける。一次資料で解消した旧疑義はUNRESOLVEDの状態一覧に従う。

### 14.1 解決が停滞した原因と完了条件の修正

本書の調査を再監査し、停止理由を以下へ分解した (DEC-114)。版数や出典数の増加を、decoderの不足が解消したことの代わりにしない。

| 原因 | 確認したこと | 今回の処置 / 残る条件 |
|---|---|---|
| encoder/decoderの作用域を同列に比較 | S02 Eq2はencoder metric集計、S01 Eq147はdecoder harmonic展開 | §6.4で区別。公開nominal500Hz区分を選ぶreferenceはjを固定し、公式訂正とは別に記録 |
| 共有章の適用説明を拾い落とした | S01 §2 p.3にSections9/11がHalf-Rate共用と明記 | 適用自体をCONFIRMEDへ訂正。欠けているε4接続/τ初期値へ不足を限定する |
| coding readinessと独立適合を同じ停止条件にした | 元の依頼は合理的なINFERREDを許し、PCM非完全一致の検証方法も求める | §12.5を資料根拠付きの明示referenceとして固定。U-014は実装規則の有無とは別の独立検証として保持 |
| 別variant/後発機能を追加してもcore欠落は埋まらない | AdV/RC/host制御/後発tone検出は旧規格の正式訂正ではない | 比較資料に留める。core残件は該当式/変数/状態の根拠で判断する |
| 入出力証拠をまだ取得していない | bit→PCM対、内部parameter観測、対象DCRのmode同定がない | 正規公開データまたは利用可能な機器でTEST_PLANを実施。未取得を検証済みへ変更しない |

今回、**全通常b1の参照展開と、error-free/既知低errorでの通常音声・silenceの連続復号手順を実装判断の残らない形にした**。採用した500Hz geometryは公報の明記に基づくprofile選択であり、TIAが欠落lを正式訂正したという証拠ではない。誤りのないspeechで未知ε4/τprevを不要にできることはEq112/115の確定分岐から導く。smoothingを丸ごと削除しない。

残る完全対応の障害には、実際の情報欠落がある。Half-Rateはε0/ε1しか持たないのに共用Eq112がε4を参照し、初回高error用τが初期表にない。missing時のquality、mute/toneを挟む全state遷移、dual toneの直接振幅配分/位相/コピー投票は、本書で確認した公開記述から一意に定まっていない。これらを0/任意seed/慣用多数決で補えば再現可能な別decoder policyは作れるが、元の依頼の「根拠のない補完をしない」に反するため、標準coreの解決とは扱わない。

通常音声referenceの実装、TIAの正式意味の同定、製品相互運用、全error/tone対応、ESP32性能を別々に判定する。前者の規則が固定できたことを後者の全完了と呼ばず、後者の未検証を理由に前者の実装規則まで空欄へ戻さない。

### 14.2 既存の対応データを優先する調査（2026-10-06追補）

当初、AMBE+2データと変換済み音声の存在報告をEV-USER-001として受入手順を定めた。保存先受領後、版0.11でS48を実読し、§14.3/14.4に結果を更新した。TEST_PLAN §7.6で原本/variant/bit配置/音声経路/frame対応を調べ、同§7.7で残件ごとの識別力と不足caseを判定する。直接PCM、外部処理済み音声、第三者decoder出力は異なる証拠として扱う (DEC-117/118)。

clean通常音声の対はmapping/量子化/予測/合成の検証に役立つが、未収録の誤り・tone・missing処理を確定しない。PCM差はadapter、variant、初期state、gain/filter、内部規則のいずれでも生じ得るので、まず前提を固定する。全列共通の校正と別の検証区間を使い、frame毎のdelay/gain最適化で仮説差を隠さない。観測が複数仮説に一致する場合、内部規則は識別不能のまま残す。

新たにNTIA/ITSの試験音声入口S47を調べたが、公開説明はWAVと聴取結果を案内しており、codecbit対の取得には至っていない。BABG販売案内からも追加内容の具体的なbit→PCM一覧を取得できなかった (DEC-116)。既存対応データの受入調査はdecoder作成なしで進められる。今の追補は証拠取得と比較方法を具体化したもので、未知規則の解決やPCM一致を宣言するものではない。

### 14.3 S48の実読で解消した点と残る点

9ファイルのhash/サイズ、360frameの行/バイナリ対応、WAVとrawの57600sample一致を検査した。S48は第三者比較に利用できる具体的な対データで、U-014の「codecbit対を全く受領していない」という状態は解消した。原本は変更していない。初回受入では生成元の記載を監査し、続くS49調査では既存DLLによる再実行一致も確認した (DEC-119/122/126)。

新たな障害は品質の意味である。末尾8frameの `frames.txt` c0_err/total_errは、本書hard FECのHamming距離と異なる。さらにJSONのsoft_fec.blocksは同じ末尾8frameでraw72と異なり、末尾4frameでは候補情報語も異なる。**raw72、本書hard候補、添付49bit、JSON soft処理結果、第三者の誤り報告を別の層として保存する**。第三者total_errを本書εTへ流用しない (DEC-121)。

先頭352frameは309 VOICE/43 SILENCE、VOICE内で18全V/140全UV/151 mixed。mixedのうち149frame・192harmonicでM500と旧比較候補Bのvが違い、資料導出referenceと第三者音声を比較する対象が具体化した。実際の合成比較は未実施なのでU-004はPARTIALのまま。末尾の厳密有効な352..355は全Vのためε4の候補差が出ず、356..359は本書品質無効。tone/明示erasure/missingの有効caseもない。S48だけでU-010/012/013の一般規則を閉じられるとは判断しない (DEC-123)。

次の通常speech検証では、streamの0からstateを維持し、calibration区間0..127と固定validation区間128..351を分ける。途中からresetして同じ期待PCMと比較しない。末尾8frameは別のFEC/state caseにする。READMEの乱数seed指定と標準のLCG状態が同一かは未確認なので、無声音を含む全sample完全一致をこの第三者対の合格条件にしない。mbelibと異なるだけで資料式を上書きせず、bit/parameter/合成/品質のどの段階に差があるかを報告する。

### 14.4 mbelibを実装参考へ使い、比較の停止原因を除く

ユーザーは正規機器の別PCMはないと回答し、mbelibを実装実現の参考にするよう指定した。そこでlocal pyambelib/mbelib-neo sourceと既存DLLを調べ、比較profile `TP-MBELIB-NEO-S48-REPLAY-v1` を固定した。詳細なhash/entry point/seed/判定はSOURCES §1.12とTEST_PLAN §7.9。新規decoderを作成せず、既存libraryのメモリ内出力を照合した (DEC-124/126)。

前節で判明したquality差の原因は解けた。local Golay helperは主に12情報bitの変更数を返すため、全符号語距離である本書εと同じ量ではない。C0の追加parity分岐も区別して計算すると、S48の誤り報告を360/360説明できる。既存DLLも72bitと49bit+添付誤り数の両経路でref raw全57600sampleを再現した (DEC-125/126)。

これを独立実装の実用的な比較基準に使える。第三者sourceではM500型割当/HOC配置が本書導出と一致する一方、silenceのf/L/保存state、初期model、noise冷開始、exp2、PCM変換に差があり、PCM不一致を全てbit/table誤りと判断してはいけない。ε4役を0、初回τを20480とする明示選択も見つかったが、標準の空白を正式に埋める証拠ではなくTHIRD_PARTY_ONLYの参照解釈である (DEC-127)。

この先はu/b、Λ/M、E、合成state、PCM変換の段階順で比較する。正規機器PCMを待つことを参考調査の停止条件にしない。実用referenceの成立、mbelib対照の一致、TIAの正式意味、DVSI/全DCR互換性は別の完成条件である。元の依頼どおり現段階の成果物は仕様と検査記録で、独立decoderコードは作成していない。

### 14.5 固定した対象について今回詰められた範囲

ユーザー指定の対象を§1へ固定し、§12.6で正常VOICE/SILENCEのvalid quality域を拡張した。通常音声の全index、初回高error、ε4によるVM候補不一致は、confidenceを明記した参照選択により実装判断をなくした。一般高errorのinvalid/mute/stateまで解決したという意味ではない (DEC-128/129)。

S49のtone rendererを追加照合し、hash固定DLLへ公開wire配置から作ったID64/AD80,100および2対2コピー入力を与えた。AD80/100のobserved peakは2801/3501で約1.24991倍。S01の相対振幅式では20 AD差が10^(.03555*20)=約5.14044倍になる。local rendererもAD/127に比例するため、この差は単なる乱数・丸めでは説明できない。2対2コピーでは当該入力条件で第1コピーを採る結果が得られた。THIRD_PARTY_ONLYの実装挙動として記録し、規格の対数振幅・投票規則へ置換しない (DEC-130)。

従ってmbelibを参考に全分岐を確認する作業は進められるが、矛盾する処理を自動で標準仕様へ取り込めない。残るU-012/013は、repeat/mute/tone/復帰ごとの状態更新を一覧化し、一次記述と第三者処理の一致/衝突/不足を判定してから採用規則を固定する。missingは外部イベントとしてT/Rの扱いも明示する。現在の到達範囲と未実施の検査はTEST_PLAN §7.10にまとめる (DEC-131)。

### 14.6 残る経路を調査・参照確定した結果（版0.13）

S01/S28/S29を公式公開endpointから再取得し、既存SHA-256と一致した。Half-Rateの反復/ミュート/トーン原文とS29 digital reference pointを再照合し、S01 p.72/p.75は画像でも確認した (DEC-132)。

S49のpublic APIで反復5回/復帰、erasure/復帰、tone/復帰、ID255、silence/復帰、高Rを試した。追加観測では、c0 parity部だけのdistance4入力をnative ECCが0/0と報告する、反復時にcurrentの新Rがprevious state copyに上書きされR0となる、4回目にcomfort後modelを初期化する、erasureで白色noiseとω0modelへ移る、ID255でvoice反復になる、高Rでもvoiceを続ける、という相違が確認された。これをTIA coreへそのまま採用しない。詳細条件/値はTEST_PLAN §7.11 (DEC-133)。

§12.7/12.8は一次の必須条件を保ち、未指定自由度に出典/推論/参照選択を付けた全event契約である。反復/MUTE/toneを跨ぐ全stateの更新表、欠落qualityの非観測扱い、独立comfort RNG、toneのnominal出力校正/dual配分/phase/コピー優先を固定した。出力値やDSP自由度の選択を、正式な標準記載や実機一致という事実へ昇格させない (DEC-134..139)。

実装者は同じprofile/入力/初期状態から、VOICE/SILENCE/REPEAT/MUTED/TONE/ZERO_TONEの処理を追加判断なしで構築できる。未確認の標準内部値はUNKNOWN/UNVERIFIEDのまま残し、PC出力/APIの採用規則を独立したrule IDでレビュー可能にした。**実行規約の全経路定義と、公式AMBE+2の全内部動作の確認は別**である。後者と独立decoderのparameter/PCM検証は未完。

## 15. 数値附録の読み方

以下の数値はS01の数学的データを転記したもの。独自推測で値を補完していない。文字列の小数桁を保持する。附録D/Eの原文転記のCONFIRMEDは、単位/プロファイル同一性/誤植訂正の承認を意味しない。全entry数・index連続性・block合計・window対称性を検査した。小数を含む18ページはpypdfとpdfplumber(use_text_flow)の抽出結果の数値token多重集合が一致した。画像確認も併用したが、全行の第三者による目視校正は未実施。

### 数値table registry (DEC-061)

| ID | index width / entries / dim | scaling | 一次資料の位置・信頼度 |
| --- | --- | --- | --- |
| PITCH | 7 / 120 / (F,L) | F列の単位UNVERIFIED、L整数 | S01 Annex L p.127、数値CONFIRMED |
| VUV | 5 / 32 / 8 | binary 0=UV,1=V | S01 Annex M p.128、数値CONFIRMED/variant差UNVERIFIED |
| BLOCKS | L9..56 / 48 / 4 | 整数harmonic数 | S01 Annex N p.129、CONFIRMED |
| GAIN | 5 / 32 / 1 | log magnitude differential | S01 Annex O p.130、CONFIRMED |
| PRBA24 | 9 / 512 / 3 | DCT coefficient、無追加scale | S01 Annex P p.131..136、CONFIRMED |
| PRBA58 | 7 / 128 / 4 | DCT coefficient、無追加scale | S01 Annex Q p.137..139、CONFIRMED |
| HOC1 | 5 / 32 / 4 | DCT coefficient、適用添字UNVERIFIED | S01 Annex R p.140、数値CONFIRMED |
| HOC2 | 4 / 16 / 4 | 同上 | S01 Annex R p.141、数値CONFIRMED |
| HOC3 | 4 / 16 / 4 | 同上 | S01 Annex R p.141、数値CONFIRMED |
| HOC4 | 3 / 8 / 4 | 同上 | S01 Annex R p.142、数値CONFIRMED |
| wR | n−110..110 / 221 / 1 | dimensionless | S01 Annex C p.81..82、CONFIRMED |
| wS | n−105..105 / 211 / 1 | dimensionless、§9.1の区分式が全値を表す | S01 Annex I p.103..104、CONFIRMED |
| INTERLEAVE | 36 / 36 / 2 | c_j bit位置 | S01 Annex S p.143、literal CONFIRMED/重複UNVERIFIED |

### 附録A — 全49 information bit (DEC-009/010)

S01 Tables15〜18 p.67〜68、S02 Table6。CONFIRMED / CORROBORATED。p番号は本書のMSB連結契約。

| p bit | u bit | index bit | indexへの重み |
| --- | --- | --- | --- |
| 0 | u0(11) | b0(6) | 2^6 |
| 1 | u0(10) | b0(5) | 2^5 |
| 2 | u0(9) | b0(4) | 2^4 |
| 3 | u0(8) | b0(3) | 2^3 |
| 4 | u0(7) | b1(4) | 2^4 |
| 5 | u0(6) | b1(3) | 2^3 |
| 6 | u0(5) | b1(2) | 2^2 |
| 7 | u0(4) | b1(1) | 2^1 |
| 8 | u0(3) | b2(4) | 2^4 |
| 9 | u0(2) | b2(3) | 2^3 |
| 10 | u0(1) | b2(2) | 2^2 |
| 11 | u0(0) | b2(1) | 2^1 |
| 12 | u1(11) | b3(8) | 2^8 |
| 13 | u1(10) | b3(7) | 2^7 |
| 14 | u1(9) | b3(6) | 2^6 |
| 15 | u1(8) | b3(5) | 2^5 |
| 16 | u1(7) | b3(4) | 2^4 |
| 17 | u1(6) | b3(3) | 2^3 |
| 18 | u1(5) | b3(2) | 2^2 |
| 19 | u1(4) | b3(1) | 2^1 |
| 20 | u1(3) | b4(6) | 2^6 |
| 21 | u1(2) | b4(5) | 2^5 |
| 22 | u1(1) | b4(4) | 2^4 |
| 23 | u1(0) | b4(3) | 2^3 |
| 24 | u2(10) | b5(4) | 2^4 |
| 25 | u2(9) | b5(3) | 2^3 |
| 26 | u2(8) | b5(2) | 2^2 |
| 27 | u2(7) | b5(1) | 2^1 |
| 28 | u2(6) | b6(3) | 2^3 |
| 29 | u2(5) | b6(2) | 2^2 |
| 30 | u2(4) | b6(1) | 2^1 |
| 31 | u2(3) | b7(3) | 2^3 |
| 32 | u2(2) | b7(2) | 2^2 |
| 33 | u2(1) | b7(1) | 2^1 |
| 34 | u2(0) | b8(2) | 2^2 |
| 35 | u3(13) | b1(0) | 2^0 |
| 36 | u3(12) | b2(0) | 2^0 |
| 37 | u3(11) | b0(2) | 2^2 |
| 38 | u3(10) | b0(1) | 2^1 |
| 39 | u3(9) | b0(0) | 2^0 |
| 40 | u3(8) | b3(0) | 2^0 |
| 41 | u3(7) | b4(2) | 2^2 |
| 42 | u3(6) | b4(1) | 2^1 |
| 43 | u3(5) | b4(0) | 2^0 |
| 44 | u3(4) | b5(0) | 2^0 |
| 45 | u3(3) | b6(0) | 2^0 |
| 46 | u3(2) | b7(0) | 2^0 |
| 47 | u3(1) | b8(1) | 2^1 |
| 48 | u3(0) | b8(0) | 2^0 |

### 附録B — Golay generator matrices (DEC-012/013)

S01 §14.2 p.68〜69。CONFIRMED。各行は左からMSB→LSB。

| input bit | G23 row | G24 row |
| --- | --- | --- |
| 11 | 10000000000011000111010 | 100000000000110001110101 |
| 10 | 01000000000001100011101 | 010000000000011000111011 |
| 9 | 00100000000011110110100 | 001000000000111101101000 |
| 8 | 00010000000001111011010 | 000100000000011110110100 |
| 7 | 00001000000000111101101 | 000010000000001111011010 |
| 6 | 00000100000011011001100 | 000001000000110110011001 |
| 5 | 00000010000001101100110 | 000000100000011011001101 |
| 4 | 00000001000000110110011 | 000000010000001101100111 |
| 3 | 00000000100011011100011 | 000000001000110111000110 |
| 2 | 00000000010010101001011 | 000000000100101010010111 |
| 1 | 00000000001010010011111 | 000000000010100100111110 |
| 0 | 00000000000110001110101 | 000000000001100011101011 |

### 附録C — S28 Annex H interleave (DEC-016)

S28 p.41 (PDF52)。CONFIRMED。S01 p.143とはsymbol34 Bit1だけ異なる。本書はS28の明示値c0(6)を採用する。

| symbol | Bit1 | Bit0 |
| --- | --- | --- |
| 0 | c0(23) | c0(5) |
| 1 | c1(10) | c2(3) |
| 2 | c0(22) | c0(4) |
| 3 | c1(9) | c2(2) |
| 4 | c0(21) | c0(3) |
| 5 | c1(8) | c2(1) |
| 6 | c0(20) | c0(2) |
| 7 | c1(7) | c2(0) |
| 8 | c0(19) | c0(1) |
| 9 | c1(6) | c3(13) |
| 10 | c0(18) | c0(0) |
| 11 | c1(5) | c3(12) |
| 12 | c0(17) | c1(22) |
| 13 | c1(4) | c3(11) |
| 14 | c0(16) | c1(21) |
| 15 | c1(3) | c3(10) |
| 16 | c0(15) | c1(20) |
| 17 | c1(2) | c3(9) |
| 18 | c0(14) | c1(19) |
| 19 | c1(1) | c3(8) |
| 20 | c0(13) | c1(18) |
| 21 | c1(0) | c3(7) |
| 22 | c0(12) | c1(17) |
| 23 | c2(10) | c3(6) |
| 24 | c0(11) | c1(16) |
| 25 | c2(9) | c3(5) |
| 26 | c0(10) | c1(15) |
| 27 | c2(8) | c3(4) |
| 28 | c0(9) | c1(14) |
| 29 | c2(7) | c3(3) |
| 30 | c0(8) | c1(13) |
| 31 | c2(6) | c3(2) |
| 32 | c0(7) | c1(12) |
| 33 | c2(5) | c3(1) |
| 34 | c0(6) | c1(11) |
| 35 | c2(4) | c3(0) |

### 附録D — PITCH (DEC-018)

S01 Annex L p.127 / S28 Annex A p.25、全120行一致。Fは原文数値を保持し、復元プロファイルではf=F cycles/sample、ω=2πF (§6.1、INFERRED)。

| b0 | F（原文数値） | L |
| --- | --- | --- |
| 0 | 0.049971 | 9 |
| 1 | 0.049215 | 9 |
| 2 | 0.048471 | 9 |
| 3 | 0.047739 | 9 |
| 4 | 0.047010 | 9 |
| 5 | 0.046299 | 9 |
| 6 | 0.045601 | 10 |
| 7 | 0.044905 | 10 |
| 8 | 0.044226 | 10 |
| 9 | 0.043558 | 10 |
| 10 | 0.042900 | 10 |
| 11 | 0.042246 | 10 |
| 12 | 0.041609 | 11 |
| 13 | 0.040979 | 11 |
| 14 | 0.040356 | 11 |
| 15 | 0.039747 | 11 |
| 16 | 0.039148 | 11 |
| 17 | 0.038559 | 11 |
| 18 | 0.037971 | 12 |
| 19 | 0.037399 | 12 |
| 20 | 0.036839 | 12 |
| 21 | 0.036278 | 12 |
| 22 | 0.035732 | 12 |
| 23 | 0.035198 | 13 |
| 24 | 0.034672 | 13 |
| 25 | 0.034145 | 13 |
| 26 | 0.033636 | 13 |
| 27 | 0.033133 | 13 |
| 28 | 0.032635 | 14 |
| 29 | 0.032148 | 14 |
| 30 | 0.031670 | 14 |
| 31 | 0.031122 | 14 |
| 32 | 0.030647 | 15 |
| 33 | 0.030184 | 15 |
| 34 | 0.029728 | 15 |
| 35 | 0.029272 | 15 |
| 36 | 0.028831 | 16 |
| 37 | 0.028395 | 16 |
| 38 | 0.027966 | 16 |
| 39 | 0.027538 | 16 |
| 40 | 0.027122 | 17 |
| 41 | 0.026712 | 17 |
| 42 | 0.026304 | 17 |
| 43 | 0.025906 | 17 |
| 44 | 0.025515 | 18 |
| 45 | 0.025129 | 18 |
| 46 | 0.024746 | 18 |
| 47 | 0.024372 | 18 |
| 48 | 0.024002 | 19 |
| 49 | 0.023636 | 19 |
| 50 | 0.023279 | 19 |
| 51 | 0.022926 | 20 |
| 52 | 0.022581 | 20 |
| 53 | 0.022236 | 20 |
| 54 | 0.021900 | 21 |
| 55 | 0.021570 | 21 |
| 56 | 0.021240 | 21 |
| 57 | 0.020920 | 22 |
| 58 | 0.020605 | 22 |
| 59 | 0.020294 | 22 |
| 60 | 0.019983 | 23 |
| 61 | 0.019684 | 23 |
| 62 | 0.019386 | 23 |
| 63 | 0.019094 | 24 |
| 64 | 0.018805 | 24 |
| 65 | 0.018520 | 24 |
| 66 | 0.018242 | 25 |
| 67 | 0.017965 | 25 |
| 68 | 0.017696 | 26 |
| 69 | 0.017431 | 26 |
| 70 | 0.017170 | 26 |
| 71 | 0.016911 | 27 |
| 72 | 0.016657 | 27 |
| 73 | 0.016409 | 28 |
| 74 | 0.016163 | 28 |
| 75 | 0.015923 | 29 |
| 76 | 0.015686 | 29 |
| 77 | 0.015411 | 30 |
| 78 | 0.015177 | 30 |
| 79 | 0.014946 | 30 |
| 80 | 0.014721 | 31 |
| 81 | 0.014496 | 31 |
| 82 | 0.014277 | 32 |
| 83 | 0.014061 | 32 |
| 84 | 0.013847 | 33 |
| 85 | 0.013636 | 33 |
| 86 | 0.013430 | 34 |
| 87 | 0.013227 | 34 |
| 88 | 0.013025 | 35 |
| 89 | 0.012829 | 36 |
| 90 | 0.012634 | 36 |
| 91 | 0.012444 | 37 |
| 92 | 0.012253 | 37 |
| 93 | 0.012068 | 38 |
| 94 | 0.011887 | 38 |
| 95 | 0.011703 | 39 |
| 96 | 0.011528 | 40 |
| 97 | 0.011353 | 40 |
| 98 | 0.011183 | 41 |
| 99 | 0.011011 | 42 |
| 100 | 0.010845 | 42 |
| 101 | 0.010681 | 43 |
| 102 | 0.010517 | 43 |
| 103 | 0.010359 | 44 |
| 104 | 0.010202 | 45 |
| 105 | 0.010050 | 46 |
| 106 | 0.009895 | 46 |
| 107 | 0.009747 | 47 |
| 108 | 0.009600 | 48 |
| 109 | 0.009453 | 48 |
| 110 | 0.009312 | 49 |
| 111 | 0.009172 | 50 |
| 112 | 0.009033 | 51 |
| 113 | 0.008896 | 52 |
| 114 | 0.008762 | 52 |
| 115 | 0.008633 | 53 |
| 116 | 0.008501 | 54 |
| 117 | 0.008375 | 55 |
| 118 | 0.008249 | 56 |
| 119 | 0.008125 | 56 |

### 附録E — VUV (DEC-019)

S01 Annex M p.128 / S28 Annex B p.26、全32行一致。v0→v7の順。特許表とのFF/E0/E0差は§6.2に保持し、本書の表を固定する。

| b1 | v0 | v1 | v2 | v3 | v4 | v5 | v6 | v7 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| 2 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 0 |
| 3 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| 4 | 1 | 1 | 1 | 1 | 1 | 1 | 0 | 0 |
| 5 | 1 | 1 | 0 | 1 | 1 | 1 | 1 | 1 |
| 6 | 1 | 1 | 1 | 0 | 1 | 1 | 1 | 1 |
| 7 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 |
| 8 | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 0 |
| 9 | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 0 |
| 10 | 1 | 1 | 1 | 0 | 0 | 0 | 0 | 0 |
| 11 | 1 | 1 | 1 | 0 | 0 | 0 | 0 | 1 |
| 12 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| 13 | 1 | 1 | 1 | 0 | 0 | 0 | 0 | 0 |
| 14 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 15 | 1 | 1 | 1 | 0 | 0 | 0 | 0 | 0 |
| 16 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 17 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 18 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 19 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 20 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 21 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 22 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 23 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 24 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 25 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 26 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 27 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 28 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 29 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 31 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

### 附録F — BLOCKS (DEC-027)

S01 Annex N p.129。CONFIRMED。

| L | J1 | J2 | J3 | J4 |
| --- | --- | --- | --- | --- |
| 9 | 2 | 2 | 2 | 3 |
| 10 | 2 | 2 | 3 | 3 |
| 11 | 2 | 3 | 3 | 3 |
| 12 | 2 | 3 | 3 | 4 |
| 13 | 3 | 3 | 3 | 4 |
| 14 | 3 | 3 | 4 | 4 |
| 15 | 3 | 3 | 4 | 5 |
| 16 | 3 | 4 | 4 | 5 |
| 17 | 3 | 4 | 5 | 5 |
| 18 | 4 | 4 | 5 | 5 |
| 19 | 4 | 4 | 5 | 6 |
| 20 | 4 | 4 | 6 | 6 |
| 21 | 4 | 5 | 6 | 6 |
| 22 | 4 | 5 | 6 | 7 |
| 23 | 5 | 5 | 6 | 7 |
| 24 | 5 | 5 | 7 | 7 |
| 25 | 5 | 6 | 7 | 7 |
| 26 | 5 | 6 | 7 | 8 |
| 27 | 5 | 6 | 8 | 8 |
| 28 | 6 | 6 | 8 | 8 |
| 29 | 6 | 6 | 8 | 9 |
| 30 | 6 | 7 | 8 | 9 |
| 31 | 6 | 7 | 9 | 9 |
| 32 | 6 | 7 | 9 | 10 |
| 33 | 7 | 7 | 9 | 10 |
| 34 | 7 | 8 | 9 | 10 |
| 35 | 7 | 8 | 10 | 10 |
| 36 | 7 | 8 | 10 | 11 |
| 37 | 8 | 8 | 10 | 11 |
| 38 | 8 | 9 | 10 | 11 |
| 39 | 8 | 9 | 11 | 11 |
| 40 | 8 | 9 | 11 | 12 |
| 41 | 8 | 9 | 11 | 13 |
| 42 | 8 | 9 | 12 | 13 |
| 43 | 8 | 10 | 12 | 13 |
| 44 | 9 | 10 | 12 | 13 |
| 45 | 9 | 10 | 12 | 14 |
| 46 | 9 | 10 | 13 | 14 |
| 47 | 9 | 11 | 13 | 14 |
| 48 | 10 | 11 | 13 | 14 |
| 49 | 10 | 11 | 13 | 15 |
| 50 | 10 | 11 | 14 | 15 |
| 51 | 10 | 12 | 14 | 15 |
| 52 | 10 | 12 | 14 | 16 |
| 53 | 11 | 12 | 14 | 16 |
| 54 | 11 | 12 | 15 | 16 |
| 55 | 11 | 12 | 15 | 17 |
| 56 | 11 | 13 | 15 | 17 |

### 附録G — GAIN (DEC-022)

S01 Annex O p.130。CONFIRMED。

| b2 | Δγ |
| --- | --- |
| 0 | -2.000000 |
| 1 | -0.670000 |
| 2 | 0.297941 |
| 3 | 0.663728 |
| 4 | 1.036829 |
| 5 | 1.438136 |
| 6 | 1.890077 |
| 7 | 2.227970 |
| 8 | 2.478289 |
| 9 | 2.667544 |
| 10 | 2.793619 |
| 11 | 2.893261 |
| 12 | 3.020630 |
| 13 | 3.138586 |
| 14 | 3.237579 |
| 15 | 3.322570 |
| 16 | 3.432367 |
| 17 | 3.571863 |
| 18 | 3.696650 |
| 19 | 3.814917 |
| 20 | 3.920932 |
| 21 | 4.022503 |
| 22 | 4.123569 |
| 23 | 4.228291 |
| 24 | 4.370569 |
| 25 | 4.543700 |
| 26 | 4.707695 |
| 27 | 4.848879 |
| 28 | 5.056757 |
| 29 | 5.326468 |
| 30 | 5.777581 |
| 31 | 6.874496 |

### 附録H — PRBA24 / PRBA58 (DEC-023/024)

S01 Annex P p.131〜136 / Annex Q p.137〜139。CONFIRMED。小数6桁は資料の値で、再学習によるcodebookではない。

#### PRBA24

| b3 | G2 | G3 | G4 |
| --- | --- | --- | --- |
| 0 | 0.526055 | -0.328567 | -0.304727 |
| 1 | 0.441044 | -0.303127 | -0.201114 |
| 2 | 1.030896 | -0.324730 | -0.397204 |
| 3 | 0.839696 | -0.351933 | -0.224909 |
| 4 | 0.272958 | -0.176118 | -0.098893 |
| 5 | 0.221466 | -0.160045 | -0.061026 |
| 6 | 0.496555 | -0.211499 | 0.047305 |
| 7 | 0.424376 | -0.223752 | 0.069911 |
| 8 | 0.264531 | -0.353355 | -0.330505 |
| 9 | 0.273650 | -0.253004 | -0.250241 |
| 10 | 0.484531 | -0.297627 | -0.071051 |
| 11 | 0.410814 | -0.224961 | -0.084998 |
| 12 | 0.039519 | -0.252904 | -0.115128 |
| 13 | 0.017423 | -0.296519 | -0.045921 |
| 14 | 0.225113 | -0.224371 | 0.037882 |
| 15 | 0.183424 | -0.260492 | 0.050491 |
| 16 | 0.308704 | -0.073205 | -0.405880 |
| 17 | 0.213125 | -0.101632 | -0.333208 |
| 18 | 0.617735 | -0.137299 | -0.213670 |
| 19 | 0.514382 | -0.126485 | -0.170204 |
| 20 | 0.130009 | -0.076955 | -0.229303 |
| 21 | 0.061740 | -0.108259 | -0.203887 |
| 22 | 0.244473 | -0.110094 | -0.051689 |
| 23 | 0.230452 | -0.076147 | -0.028190 |
| 24 | 0.059837 | -0.254595 | -0.562704 |
| 25 | 0.011630 | -0.135223 | -0.432791 |
| 26 | 0.207077 | -0.152248 | -0.148391 |
| 27 | 0.158078 | -0.128800 | -0.122150 |
| 28 | -0.265982 | -0.144742 | -0.199894 |
| 29 | -0.356479 | -0.204740 | -0.156465 |
| 30 | 0.000324 | -0.139549 | -0.066471 |
| 31 | 0.001888 | -0.170557 | -0.025025 |
| 32 | 0.402913 | -0.581478 | -0.274626 |
| 33 | 0.191289 | -0.540335 | -0.193040 |
| 34 | 0.632914 | -0.401410 | -0.006636 |
| 35 | 0.471086 | -0.463144 | 0.061489 |
| 36 | 0.044829 | -0.438487 | 0.033433 |
| 37 | 0.015513 | -0.539475 | -0.006719 |
| 38 | 0.336218 | -0.351311 | 0.214087 |
| 39 | 0.239967 | -0.380836 | 0.157681 |
| 40 | 0.347609 | -0.901619 | -0.688432 |
| 41 | 0.064067 | -0.826753 | -0.492089 |
| 42 | 0.303089 | -0.396757 | -0.108446 |
| 43 | 0.235590 | -0.446122 | 0.006437 |
| 44 | -0.236964 | -0.652532 | -0.135520 |
| 45 | -0.418285 | -0.793014 | -0.034730 |
| 46 | -0.038262 | -0.516984 | 0.273681 |
| 47 | -0.037419 | -0.958198 | 0.214749 |
| 48 | 0.061624 | -0.238233 | -0.237184 |
| 49 | -0.013944 | -0.235704 | -0.204811 |
| 50 | 0.286428 | -0.210542 | -0.029587 |
| 51 | 0.257656 | -0.261837 | -0.056566 |
| 52 | -0.235852 | -0.310760 | -0.165147 |
| 53 | -0.334949 | -0.385870 | -0.197362 |
| 54 | 0.094870 | -0.241144 | 0.059122 |
| 55 | 0.060177 | -0.225884 | 0.031140 |
| 56 | -0.301184 | -0.306545 | -0.446189 |
| 57 | -0.293528 | -0.504146 | -0.429844 |
| 58 | -0.055084 | -0.379015 | -0.125887 |
| 59 | -0.115434 | -0.375008 | -0.059939 |
| 60 | -0.777425 | -0.592163 | -0.107585 |
| 61 | -0.950500 | -0.893847 | -0.181762 |
| 62 | -0.259402 | -0.396726 | 0.010357 |
| 63 | -0.368905 | -0.449026 | 0.038299 |
| 64 | 0.279719 | -0.063196 | -0.184628 |
| 65 | 0.255265 | -0.067248 | -0.121124 |
| 66 | 0.458433 | -0.103777 | 0.010074 |
| 67 | 0.437231 | -0.092496 | -0.031028 |
| 68 | 0.082265 | -0.028050 | -0.041262 |
| 69 | 0.045920 | -0.051719 | -0.030155 |
| 70 | 0.271149 | -0.043613 | 0.112085 |
| 71 | 0.246881 | -0.065274 | 0.105436 |
| 72 | 0.056590 | -0.117773 | -0.142283 |
| 73 | 0.058824 | -0.104418 | -0.099608 |
| 74 | 0.213781 | -0.111974 | 0.031269 |
| 75 | 0.187554 | -0.070340 | 0.011834 |
| 76 | -0.185701 | -0.081106 | -0.073803 |
| 77 | -0.266112 | -0.074133 | -0.085370 |
| 78 | -0.029368 | -0.046490 | 0.124679 |
| 79 | -0.017378 | -0.102882 | 0.140482 |
| 80 | 0.114700 | 0.092738 | -0.244271 |
| 81 | 0.072922 | 0.007863 | -0.231476 |
| 82 | 0.270022 | 0.031819 | -0.094208 |
| 83 | 0.254403 | 0.024805 | -0.050389 |
| 84 | -0.182905 | 0.021629 | -0.168481 |
| 85 | -0.225864 | -0.010109 | -0.130374 |
| 86 | 0.040089 | 0.013969 | 0.016028 |
| 87 | 0.001442 | 0.010551 | 0.032942 |
| 88 | -0.287472 | -0.036130 | -0.296798 |
| 89 | -0.332344 | -0.108862 | -0.342196 |
| 90 | 0.012700 | 0.022917 | -0.052501 |
| 91 | -0.040681 | -0.001805 | -0.050548 |
| 92 | -0.718522 | -0.061234 | -0.278820 |
| 93 | -0.879205 | -0.213588 | -0.303508 |
| 94 | -0.234102 | -0.065407 | 0.013686 |
| 95 | -0.281223 | -0.076139 | 0.046830 |
| 96 | 0.141967 | -0.193679 | -0.055697 |
| 97 | 0.100318 | -0.161222 | -0.063062 |
| 98 | 0.265859 | -0.132747 | 0.078209 |
| 99 | 0.244805 | -0.139776 | 0.122123 |
| 100 | -0.121802 | -0.179976 | 0.031732 |
| 101 | -0.185318 | -0.214011 | 0.018117 |
| 102 | 0.047014 | -0.153961 | 0.218068 |
| 103 | 0.047305 | -0.187402 | 0.282114 |
| 104 | -0.027533 | -0.415868 | -0.333841 |
| 105 | -0.125886 | -0.334492 | -0.290317 |
| 106 | -0.030602 | -0.190918 | 0.097454 |
| 107 | -0.054936 | -0.209948 | 0.158977 |
| 108 | -0.507223 | -0.295876 | -0.217183 |
| 109 | -0.581733 | -0.403194 | -0.208936 |
| 110 | -0.299719 | -0.289679 | 0.297101 |
| 111 | -0.363169 | -0.362718 | 0.436529 |
| 112 | -0.124627 | -0.042100 | -0.157011 |
| 113 | -0.161571 | -0.092846 | -0.183636 |
| 114 | 0.084520 | -0.100217 | -0.000901 |
| 115 | 0.055655 | -0.136381 | 0.032764 |
| 116 | -0.545087 | -0.197713 | -0.026888 |
| 117 | -0.662772 | -0.179815 | 0.026419 |
| 118 | -0.165583 | -0.148913 | 0.090382 |
| 119 | -0.240772 | -0.182830 | 0.105474 |
| 120 | -0.576315 | -0.359473 | -0.456844 |
| 121 | -0.713430 | -0.554156 | -0.476739 |
| 122 | -0.275628 | -0.223640 | -0.051584 |
| 123 | -0.359501 | -0.230758 | -0.027006 |
| 124 | -1.282559 | -0.284807 | -0.233743 |
| 125 | -1.060476 | -0.399911 | -0.562698 |
| 126 | -0.871952 | -0.272197 | 0.016126 |
| 127 | -0.747922 | -0.329404 | 0.276696 |
| 128 | 0.643086 | 0.046175 | -0.660078 |
| 129 | 0.738204 | -0.127844 | -0.433708 |
| 130 | 1.158072 | 0.025571 | -0.177856 |
| 131 | 0.974840 | -0.009417 | -0.112337 |
| 132 | 0.418014 | 0.032741 | -0.124545 |
| 133 | 0.381422 | -0.001557 | -0.085504 |
| 134 | 0.768280 | 0.056085 | 0.095375 |
| 135 | 0.680004 | 0.052035 | 0.152318 |
| 136 | 0.473182 | 0.012560 | -0.264221 |
| 137 | 0.345153 | 0.036627 | -0.248756 |
| 138 | 0.746238 | -0.025880 | -0.106050 |
| 139 | 0.644319 | -0.058256 | -0.095133 |
| 140 | 0.185924 | -0.022230 | -0.070540 |
| 141 | 0.146068 | -0.009550 | -0.057871 |
| 142 | 0.338488 | 0.013022 | 0.069961 |
| 143 | 0.298969 | 0.047403 | 0.052598 |
| 144 | 0.346002 | 0.256253 | -0.380261 |
| 145 | 0.313092 | 0.163821 | -0.314004 |
| 146 | 0.719154 | 0.103108 | -0.252648 |
| 147 | 0.621429 | 0.172423 | -0.265180 |
| 148 | 0.240461 | 0.104684 | -0.202582 |
| 149 | 0.206946 | 0.139642 | -0.138016 |
| 150 | 0.359915 | 0.101273 | -0.052997 |
| 151 | 0.318117 | 0.125888 | -0.003486 |
| 152 | 0.150452 | 0.050219 | -0.409155 |
| 153 | 0.188753 | 0.091894 | -0.325733 |
| 154 | 0.334922 | 0.029098 | -0.098587 |
| 155 | 0.324508 | 0.015809 | -0.135408 |
| 156 | -0.042506 | 0.038667 | -0.208535 |
| 157 | -0.083003 | 0.094758 | -0.174054 |
| 158 | 0.094773 | 0.102653 | -0.025701 |
| 159 | 0.063284 | 0.118703 | -0.000071 |
| 160 | 0.355965 | -0.139239 | -0.191705 |
| 161 | 0.392742 | -0.105496 | -0.132103 |
| 162 | 0.663678 | -0.204627 | -0.031242 |
| 163 | 0.609381 | -0.146914 | 0.079610 |
| 164 | 0.151855 | -0.132843 | -0.007125 |
| 165 | 0.146404 | -0.161917 | 0.024842 |
| 166 | 0.400524 | -0.135221 | 0.232289 |
| 167 | 0.324931 | -0.116605 | 0.253458 |
| 168 | 0.169066 | -0.215132 | -0.185604 |
| 169 | 0.128681 | -0.189394 | -0.160279 |
| 170 | 0.356194 | -0.116992 | -0.038381 |
| 171 | 0.342866 | -0.144687 | 0.020265 |
| 172 | -0.065545 | -0.202593 | -0.043688 |
| 173 | -0.124296 | -0.260225 | -0.035370 |
| 174 | 0.083224 | -0.235149 | 0.153301 |
| 175 | 0.046256 | -0.309608 | 0.190944 |
| 176 | 0.187385 | -0.008168 | -0.198575 |
| 177 | 0.190401 | -0.018699 | -0.136858 |
| 178 | 0.398009 | -0.025700 | -0.007458 |
| 179 | 0.346948 | -0.022258 | -0.020905 |
| 180 | -0.047064 | -0.085629 | -0.080677 |
| 181 | -0.067523 | -0.128972 | -0.119538 |
| 182 | 0.186086 | -0.016828 | 0.070014 |
| 183 | 0.187364 | 0.017133 | 0.075949 |
| 184 | -0.112669 | -0.037433 | -0.298944 |
| 185 | -0.068276 | -0.114504 | -0.265795 |
| 186 | 0.147510 | -0.040616 | -0.013687 |
| 187 | 0.133084 | -0.062849 | -0.032637 |
| 188 | -0.416571 | -0.041544 | -0.125088 |
| 189 | -0.505337 | -0.044193 | -0.157651 |
| 190 | -0.154132 | -0.075106 | 0.050466 |
| 191 | -0.148036 | -0.059719 | 0.121516 |
| 192 | 0.490555 | 0.157659 | -0.222208 |
| 193 | 0.436700 | 0.120500 | -0.205869 |
| 194 | 0.754525 | 0.269323 | 0.045810 |
| 195 | 0.645077 | 0.271923 | 0.013942 |
| 196 | 0.237023 | 0.115337 | -0.026429 |
| 197 | 0.204895 | 0.121020 | -0.008541 |
| 198 | 0.383999 | 0.153963 | 0.171763 |
| 199 | 0.385026 | 0.222074 | 0.239731 |
| 200 | 0.198232 | 0.072972 | -0.108179 |
| 201 | 0.147882 | 0.074743 | -0.123341 |
| 202 | 0.390929 | 0.075205 | 0.081828 |
| 203 | 0.341623 | 0.089405 | 0.069389 |
| 204 | -0.003381 | 0.159694 | -0.016026 |
| 205 | -0.043653 | 0.206860 | -0.040729 |
| 206 | 0.135515 | 0.107824 | 0.179310 |
| 207 | 0.081086 | 0.119673 | 0.174282 |
| 208 | 0.192637 | 0.400335 | -0.341906 |
| 209 | 0.171196 | 0.284921 | -0.221516 |
| 210 | 0.377807 | 0.359087 | -0.151523 |
| 211 | 0.411052 | 0.297925 | -0.099774 |
| 212 | -0.010060 | 0.261887 | -0.149567 |
| 213 | -0.107877 | 0.287756 | -0.116982 |
| 214 | 0.158003 | 0.209727 | 0.077988 |
| 215 | 0.109710 | 0.232272 | 0.088135 |
| 216 | 0.000698 | 0.209353 | -0.395208 |
| 217 | -0.094015 | 0.230322 | -0.279928 |
| 218 | 0.137355 | 0.230881 | -0.124115 |
| 219 | 0.103058 | 0.166855 | -0.100386 |
| 220 | -0.305058 | 0.305422 | -0.176026 |
| 221 | -0.422049 | 0.337137 | -0.293297 |
| 222 | -0.121744 | 0.185124 | 0.048115 |
| 223 | -0.171052 | 0.200312 | 0.052812 |
| 224 | 0.224091 | -0.010673 | -0.019727 |
| 225 | 0.200266 | -0.020167 | 0.001798 |
| 226 | 0.382742 | 0.032362 | 0.161665 |
| 227 | 0.345631 | -0.019705 | 0.164451 |
| 228 | 0.029431 | 0.045010 | 0.071518 |
| 229 | 0.031940 | 0.010876 | 0.087037 |
| 230 | 0.181935 | 0.039112 | 0.202316 |
| 231 | 0.181810 | 0.033189 | 0.253435 |
| 232 | -0.008677 | -0.066679 | -0.144737 |
| 233 | -0.021768 | -0.021288 | -0.125903 |
| 234 | 0.136766 | 0.000100 | 0.059449 |
| 235 | 0.135405 | -0.020446 | 0.103793 |
| 236 | -0.289115 | 0.039747 | -0.012256 |
| 237 | -0.338683 | 0.025909 | -0.034058 |
| 238 | -0.016515 | 0.048584 | 0.197981 |
| 239 | -0.046790 | 0.011816 | 0.199964 |
| 240 | 0.094214 | 0.127422 | -0.169936 |
| 241 | 0.048279 | 0.096189 | -0.148153 |
| 242 | 0.217391 | 0.081732 | 0.013677 |
| 243 | 0.179656 | 0.084671 | 0.031434 |
| 244 | -0.227367 | 0.118176 | -0.039803 |
| 245 | -0.327096 | 0.159747 | -0.018931 |
| 246 | 0.000834 | 0.113118 | 0.125325 |
| 247 | -0.014617 | 0.128924 | 0.163776 |
| 248 | -0.254570 | 0.154329 | -0.232018 |
| 249 | -0.353068 | 0.124341 | -0.174409 |
| 250 | -0.061004 | 0.107744 | 0.037257 |
| 251 | -0.100991 | 0.080302 | 0.062701 |
| 252 | -0.927022 | 0.285660 | -0.240549 |
| 253 | -1.153224 | 0.277232 | -0.322538 |
| 254 | -0.569012 | 0.108135 | 0.172634 |
| 255 | -0.555273 | 0.131461 | 0.325930 |
| 256 | 0.518847 | 0.065683 | -0.132877 |
| 257 | 0.501324 | -0.006585 | -0.094884 |
| 258 | 1.066190 | -0.150380 | 0.201791 |
| 259 | 0.858377 | -0.166415 | 0.081686 |
| 260 | 0.320584 | -0.031499 | 0.039534 |
| 261 | 0.311442 | -0.075120 | 0.026013 |
| 262 | 0.625829 | -0.019856 | 0.346041 |
| 263 | 0.525271 | -0.003948 | 0.284868 |
| 264 | 0.312594 | -0.075673 | -0.066642 |
| 265 | 0.295732 | -0.057895 | -0.042207 |
| 266 | 0.550446 | -0.029110 | 0.046850 |
| 267 | 0.465467 | -0.068987 | 0.096167 |
| 268 | 0.122669 | -0.051786 | 0.044283 |
| 269 | 0.079669 | -0.044145 | 0.045805 |
| 270 | 0.238778 | -0.031835 | 0.171694 |
| 271 | 0.200734 | -0.072619 | 0.178726 |
| 272 | 0.342512 | 0.131270 | -0.163021 |
| 273 | 0.294028 | 0.111759 | -0.125793 |
| 274 | 0.589523 | 0.121808 | -0.049372 |
| 275 | 0.550506 | 0.132318 | 0.017485 |
| 276 | 0.164280 | 0.047560 | -0.058383 |
| 277 | 0.120110 | 0.049242 | -0.052403 |
| 278 | 0.269181 | 0.035000 | 0.103494 |
| 279 | 0.297466 | 0.038517 | 0.139289 |
| 280 | 0.094549 | -0.030880 | -0.153376 |
| 281 | 0.080363 | 0.024359 | -0.127578 |
| 282 | 0.281351 | 0.055178 | 0.000155 |
| 283 | 0.234900 | 0.039477 | 0.013957 |
| 284 | -0.118161 | 0.011976 | -0.034270 |
| 285 | -0.157654 | 0.027765 | -0.005010 |
| 286 | 0.102631 | 0.027283 | 0.099723 |
| 287 | 0.077285 | 0.052532 | 0.115583 |
| 288 | 0.329398 | -0.278552 | 0.016316 |
| 289 | 0.305993 | -0.267896 | 0.094952 |
| 290 | 0.775270 | -0.394995 | 0.290748 |
| 291 | 0.583180 | -0.252159 | 0.285391 |
| 292 | 0.192226 | -0.182242 | 0.126859 |
| 293 | 0.185908 | -0.245779 | 0.159940 |
| 294 | 0.346293 | -0.250404 | 0.355682 |
| 295 | 0.354160 | -0.364521 | 0.472337 |
| 296 | 0.134942 | -0.313666 | -0.115181 |
| 297 | 0.126077 | -0.286568 | -0.039927 |
| 298 | 0.405618 | -0.211792 | 0.199095 |
| 299 | 0.312099 | -0.213642 | 0.190972 |
| 300 | -0.071392 | -0.297366 | 0.081426 |
| 301 | -0.165839 | -0.301986 | 0.160640 |
| 302 | 0.147808 | -0.290712 | 0.298198 |
| 303 | 0.063302 | -0.310149 | 0.396302 |
| 304 | 0.141444 | -0.081377 | -0.076621 |
| 305 | 0.115936 | -0.104440 | -0.039885 |
| 306 | 0.367023 | -0.087281 | 0.096390 |
| 307 | 0.330038 | -0.117958 | 0.127050 |
| 308 | 0.002897 | -0.062454 | 0.025151 |
| 309 | -0.052404 | -0.082200 | 0.041975 |
| 310 | 0.181553 | -0.137004 | 0.230489 |
| 311 | 0.140768 | -0.094604 | 0.265928 |
| 312 | -0.101763 | -0.209566 | -0.135964 |
| 313 | -0.159056 | -0.191005 | -0.095509 |
| 314 | 0.045016 | -0.081562 | 0.075942 |
| 315 | 0.016808 | -0.112482 | 0.068593 |
| 316 | -0.408578 | -0.132377 | 0.079163 |
| 317 | -0.431534 | -0.214646 | 0.157714 |
| 318 | -0.096931 | -0.101938 | 0.200304 |
| 319 | -0.167867 | -0.114851 | 0.262964 |
| 320 | 0.393882 | 0.086002 | 0.008961 |
| 321 | 0.338747 | 0.048405 | -0.004187 |
| 322 | 0.877844 | 0.374373 | 0.171008 |
| 323 | 0.740790 | 0.324525 | 0.242248 |
| 324 | 0.200218 | 0.070150 | 0.085891 |
| 325 | 0.171760 | 0.090531 | 0.102579 |
| 326 | 0.314263 | 0.126417 | 0.322833 |
| 327 | 0.313523 | 0.065445 | 0.403855 |
| 328 | 0.164261 | 0.057745 | -0.005490 |
| 329 | 0.122141 | 0.024122 | 0.009190 |
| 330 | 0.308248 | 0.078401 | 0.180577 |
| 331 | 0.251222 | 0.073868 | 0.160457 |
| 332 | -0.047526 | 0.023725 | 0.086336 |
| 333 | -0.091643 | 0.005539 | 0.093179 |
| 334 | 0.079339 | 0.044135 | 0.206697 |
| 335 | 0.104213 | 0.011277 | 0.240060 |
| 336 | 0.226607 | 0.186234 | -0.056881 |
| 337 | 0.173281 | 0.158131 | -0.059413 |
| 338 | 0.339400 | 0.214501 | 0.052905 |
| 339 | 0.309166 | 0.188181 | 0.058028 |
| 340 | 0.014442 | 0.194715 | 0.048945 |
| 341 | -0.028793 | 0.194766 | 0.089078 |
| 342 | 0.069564 | 0.206743 | 0.193568 |
| 343 | 0.091532 | 0.202786 | 0.269680 |
| 344 | -0.071196 | 0.135604 | -0.103744 |
| 345 | -0.118288 | 0.152837 | -0.060151 |
| 346 | 0.146856 | 0.143174 | 0.061789 |
| 347 | 0.104379 | 0.143672 | 0.056797 |
| 348 | -0.541832 | 0.250034 | -0.017602 |
| 349 | -0.641583 | 0.278411 | -0.111909 |
| 350 | -0.094447 | 0.159393 | 0.164848 |
| 351 | -0.113612 | 0.120702 | 0.221656 |
| 352 | 0.204918 | -0.078894 | 0.075524 |
| 353 | 0.161232 | -0.090256 | 0.088701 |
| 354 | 0.378460 | -0.033687 | 0.309964 |
| 355 | 0.311701 | -0.049984 | 0.316881 |
| 356 | 0.019311 | -0.050048 | 0.212387 |
| 357 | 0.002473 | -0.062855 | 0.278462 |
| 358 | 0.151448 | -0.090652 | 0.410031 |
| 359 | 0.162778 | -0.071291 | 0.531252 |
| 360 | -0.083704 | -0.076839 | -0.020798 |
| 361 | -0.092832 | -0.043492 | 0.029202 |
| 362 | 0.136844 | -0.077791 | 0.186493 |
| 363 | 0.089536 | -0.086826 | 0.184711 |
| 364 | -0.270255 | -0.058858 | 0.173048 |
| 365 | -0.350416 | -0.009219 | 0.273260 |
| 366 | -0.105248 | -0.205534 | 0.425159 |
| 367 | -0.135030 | -0.197464 | 0.623550 |
| 368 | -0.051717 | 0.069756 | -0.043829 |
| 369 | -0.081050 | 0.056947 | -0.000205 |
| 370 | 0.190388 | 0.016366 | 0.145922 |
| 371 | 0.142662 | 0.002575 | 0.159182 |
| 372 | -0.352890 | 0.011117 | 0.091040 |
| 373 | -0.367374 | 0.056547 | 0.147209 |
| 374 | -0.003179 | 0.026570 | 0.282541 |
| 375 | -0.069934 | -0.005171 | 0.337678 |
| 376 | -0.496181 | 0.026464 | 0.019432 |
| 377 | -0.690384 | 0.069313 | -0.004175 |
| 378 | -0.146138 | 0.046372 | 0.161839 |
| 379 | -0.197581 | 0.034093 | 0.241003 |
| 380 | -0.989567 | 0.040993 | 0.049384 |
| 381 | -1.151075 | 0.210556 | 0.237374 |
| 382 | -0.335366 | -0.058208 | 0.480168 |
| 383 | -0.502419 | -0.093761 | 0.675240 |
| 384 | 0.862548 | 0.264137 | -0.294905 |
| 385 | 0.782668 | 0.251324 | -0.122108 |
| 386 | 1.597797 | 0.463818 | -0.133153 |
| 387 | 1.615756 | 0.060653 | 0.084764 |
| 388 | 0.435588 | 0.209832 | 0.095050 |
| 389 | 0.431013 | 0.165328 | 0.047909 |
| 390 | 1.248164 | 0.265923 | 0.488086 |
| 391 | 1.009933 | 0.345440 | 0.473702 |
| 392 | 0.477017 | 0.194237 | -0.058012 |
| 393 | 0.401362 | 0.186915 | -0.054137 |
| 394 | 1.202158 | 0.284782 | -0.066531 |
| 395 | 1.064907 | 0.203766 | 0.046383 |
| 396 | 0.255848 | 0.133398 | 0.046049 |
| 397 | 0.218680 | 0.128833 | 0.065326 |
| 398 | 0.490817 | 0.182041 | 0.286583 |
| 399 | 0.440714 | 0.106576 | 0.301120 |
| 400 | 0.604263 | 0.522925 | -0.238629 |
| 401 | 0.526329 | 0.377577 | -0.198100 |
| 402 | 1.038632 | 0.606242 | -0.121253 |
| 403 | 0.995283 | 0.552202 | 0.110700 |
| 404 | 0.262232 | 0.313664 | -0.086909 |
| 405 | 0.230835 | 0.273385 | -0.054268 |
| 406 | 0.548466 | 0.490721 | 0.278201 |
| 407 | 0.466984 | 0.355859 | 0.289160 |
| 408 | 0.367137 | 0.236160 | -0.228114 |
| 409 | 0.309359 | 0.233843 | -0.171325 |
| 410 | 0.465268 | 0.276569 | 0.010951 |
| 411 | 0.378124 | 0.250237 | 0.011131 |
| 412 | 0.061885 | 0.296810 | -0.011420 |
| 413 | 0.000125 | 0.350029 | -0.011277 |
| 414 | 0.163815 | 0.261191 | 0.175863 |
| 415 | 0.165132 | 0.308797 | 0.227800 |
| 416 | 0.461418 | 0.052075 | -0.016543 |
| 417 | 0.472372 | 0.046962 | 0.045746 |
| 418 | 0.856406 | 0.136415 | 0.245074 |
| 419 | 0.834616 | 0.003254 | 0.372643 |
| 420 | 0.337869 | 0.036994 | 0.232513 |
| 421 | 0.267414 | 0.027593 | 0.252779 |
| 422 | 0.584983 | 0.113046 | 0.583119 |
| 423 | 0.475406 | -0.024234 | 0.655070 |
| 424 | 0.264823 | -0.029292 | 0.004270 |
| 425 | 0.246071 | -0.019109 | 0.030048 |
| 426 | 0.477401 | 0.021039 | 0.155448 |
| 427 | 0.458453 | -0.043959 | 0.187850 |
| 428 | 0.067059 | -0.061227 | 0.126904 |
| 429 | 0.044608 | -0.034575 | 0.150205 |
| 430 | 0.191304 | -0.003810 | 0.316776 |
| 431 | 0.153078 | 0.029915 | 0.361303 |
| 432 | 0.320704 | 0.178950 | -0.088835 |
| 433 | 0.300866 | 0.137645 | -0.056893 |
| 434 | 0.553442 | 0.162339 | 0.131987 |
| 435 | 0.490083 | 0.123682 | 0.146163 |
| 436 | 0.118950 | 0.083109 | 0.034052 |
| 437 | 0.099344 | 0.066212 | 0.054329 |
| 438 | 0.228325 | 0.122445 | 0.309219 |
| 439 | 0.172093 | 0.135754 | 0.323361 |
| 440 | 0.064213 | 0.063405 | -0.058243 |
| 441 | 0.011906 | 0.088795 | -0.069678 |
| 442 | 0.194232 | 0.129185 | 0.125708 |
| 443 | 0.155182 | 0.174013 | 0.144099 |
| 444 | -0.217068 | 0.112731 | 0.093497 |
| 445 | -0.307590 | 0.171146 | 0.110735 |
| 446 | -0.014897 | 0.138094 | 0.232455 |
| 447 | -0.036936 | 0.170135 | 0.279166 |
| 448 | 0.681886 | 0.437121 | 0.078458 |
| 449 | 0.548559 | 0.376914 | 0.092485 |
| 450 | 1.259194 | 0.901494 | 0.256085 |
| 451 | 1.296139 | 0.607949 | 0.302184 |
| 452 | 0.319619 | 0.307231 | 0.099647 |
| 453 | 0.287232 | 0.359355 | 0.186844 |
| 454 | 0.751306 | 0.676688 | 0.499386 |
| 455 | 0.479609 | 0.553030 | 0.560447 |
| 456 | 0.276377 | 0.214032 | -0.003661 |
| 457 | 0.238146 | 0.223595 | 0.028806 |
| 458 | 0.542688 | 0.266205 | 0.171393 |
| 459 | 0.460188 | 0.283979 | 0.158288 |
| 460 | 0.057385 | 0.309853 | 0.144517 |
| 461 | -0.006881 | 0.348152 | 0.097310 |
| 462 | 0.244434 | 0.247298 | 0.322601 |
| 463 | 0.253992 | 0.335420 | 0.402241 |
| 464 | 0.354006 | 0.579776 | -0.130176 |
| 465 | 0.267043 | 0.461976 | -0.058178 |
| 466 | 0.534049 | 0.626549 | 0.046747 |
| 467 | 0.441835 | 0.468260 | 0.057556 |
| 468 | 0.110477 | 0.628795 | 0.102950 |
| 469 | 0.031409 | 0.489068 | 0.090605 |
| 470 | 0.229564 | 0.525640 | 0.325454 |
| 471 | 0.105570 | 0.582151 | 0.509738 |
| 472 | 0.005690 | 0.521474 | -0.157885 |
| 473 | 0.104463 | 0.424022 | -0.080647 |
| 474 | 0.223784 | 0.389860 | 0.060904 |
| 475 | 0.159806 | 0.340571 | 0.062061 |
| 476 | -0.173976 | 0.573425 | 0.027383 |
| 477 | -0.376008 | 0.587868 | 0.133042 |
| 478 | -0.051773 | 0.348339 | 0.231923 |
| 479 | -0.122571 | 0.473049 | 0.251159 |
| 480 | 0.324321 | 0.148510 | 0.116006 |
| 481 | 0.282263 | 0.121730 | 0.114016 |
| 482 | 0.690108 | 0.256346 | 0.418128 |
| 483 | 0.542523 | 0.294427 | 0.461973 |
| 484 | 0.056944 | 0.107667 | 0.281797 |
| 485 | 0.027844 | 0.106858 | 0.355071 |
| 486 | 0.160456 | 0.177656 | 0.528819 |
| 487 | 0.227537 | 0.177976 | 0.689465 |
| 488 | 0.111585 | 0.097896 | 0.109244 |
| 489 | 0.083994 | 0.133245 | 0.115789 |
| 490 | 0.208740 | 0.142084 | 0.208953 |
| 491 | 0.156072 | 0.143303 | 0.231368 |
| 492 | -0.185830 | 0.214347 | 0.309774 |
| 493 | -0.311053 | 0.240517 | 0.328512 |
| 494 | -0.041749 | 0.090901 | 0.511373 |
| 495 | -0.156164 | 0.098486 | 0.478020 |
| 496 | 0.151543 | 0.263073 | -0.033471 |
| 497 | 0.126322 | 0.213004 | -0.007014 |
| 498 | 0.245313 | 0.217564 | 0.120210 |
| 499 | 0.259136 | 0.225542 | 0.176601 |
| 500 | -0.190632 | 0.260214 | 0.141755 |
| 501 | -0.189271 | 0.331768 | 0.170606 |
| 502 | 0.054763 | 0.294766 | 0.357775 |
| 503 | -0.033724 | 0.257645 | 0.365069 |
| 504 | -0.184971 | 0.396532 | 0.057728 |
| 505 | -0.293313 | 0.400259 | 0.001123 |
| 506 | -0.015219 | 0.232287 | 0.177913 |
| 507 | -0.022524 | 0.244724 | 0.240753 |
| 508 | -0.520342 | 0.347950 | 0.249265 |
| 509 | -0.671997 | 0.410782 | 0.153434 |
| 510 | -0.253089 | 0.412356 | 0.489854 |
| 511 | -0.410922 | 0.562454 | 0.543891 |

#### PRBA58

| b4 | G5 | G6 | G7 | G8 |
| --- | --- | --- | --- | --- |
| 0 | -0.103660 | 0.094597 | -0.013149 | 0.081501 |
| 1 | -0.170709 | 0.129958 | -0.057316 | 0.112324 |
| 2 | -0.095113 | 0.080892 | -0.027554 | 0.003371 |
| 3 | -0.154153 | 0.113437 | -0.074522 | 0.003446 |
| 4 | -0.109553 | 0.153519 | 0.006858 | 0.040930 |
| 5 | -0.181931 | 0.217882 | -0.019042 | 0.040049 |
| 6 | -0.096246 | 0.144191 | -0.024147 | -0.035120 |
| 7 | -0.174811 | 0.193357 | -0.054261 | -0.071700 |
| 8 | -0.183241 | -0.052840 | 0.117923 | 0.030960 |
| 9 | -0.242634 | 0.009075 | 0.098007 | 0.091643 |
| 10 | -0.143847 | -0.028529 | 0.040171 | -0.002812 |
| 11 | -0.198809 | 0.006990 | 0.020668 | 0.026641 |
| 12 | -0.233172 | -0.028793 | 0.140130 | -0.071927 |
| 13 | -0.309313 | 0.056873 | 0.108262 | -0.018930 |
| 14 | -0.172782 | -0.002037 | 0.048755 | -0.087065 |
| 15 | -0.242901 | 0.036076 | 0.015064 | -0.064366 |
| 16 | 0.077107 | 0.172685 | 0.159939 | 0.097456 |
| 17 | 0.024820 | 0.209676 | 0.087347 | 0.105204 |
| 18 | 0.085113 | 0.151639 | 0.084272 | 0.022747 |
| 19 | 0.047975 | 0.196695 | 0.038770 | 0.029953 |
| 20 | 0.113925 | 0.236813 | 0.176121 | 0.016635 |
| 21 | 0.009708 | 0.267969 | 0.127660 | 0.015872 |
| 22 | 0.114044 | 0.202311 | 0.096892 | -0.043071 |
| 23 | 0.047219 | 0.260395 | 0.050952 | -0.046996 |
| 24 | -0.055095 | 0.034041 | 0.200464 | 0.039050 |
| 25 | -0.061582 | 0.069566 | 0.113048 | 0.027511 |
| 26 | -0.025469 | 0.040440 | 0.132777 | -0.039098 |
| 27 | -0.031388 | 0.064010 | 0.067559 | -0.017117 |
| 28 | -0.074386 | 0.086579 | 0.228232 | -0.055461 |
| 29 | -0.107352 | 0.120874 | 0.137364 | -0.030252 |
| 30 | -0.036897 | 0.089972 | 0.155831 | -0.128475 |
| 31 | -0.059070 | 0.097879 | 0.084489 | -0.075821 |
| 32 | -0.050865 | -0.025167 | -0.086636 | 0.011256 |
| 33 | -0.051426 | 0.013301 | -0.144665 | 0.038541 |
| 34 | -0.073831 | -0.028917 | -0.142416 | -0.025268 |
| 35 | -0.083910 | 0.015004 | -0.227113 | -0.002808 |
| 36 | -0.030840 | -0.009326 | -0.070517 | -0.041304 |
| 37 | -0.022018 | 0.029381 | -0.124961 | -0.031624 |
| 38 | -0.064222 | -0.014640 | -0.108798 | -0.092342 |
| 39 | -0.038801 | 0.038133 | -0.188992 | -0.094221 |
| 40 | -0.154059 | -0.183932 | -0.019894 | 0.082105 |
| 41 | -0.188022 | -0.113072 | -0.117380 | 0.090911 |
| 42 | -0.243301 | -0.207086 | -0.053735 | -0.001975 |
| 43 | -0.275931 | -0.121035 | -0.161261 | 0.004231 |
| 44 | -0.118142 | -0.157537 | -0.036594 | -0.008679 |
| 45 | -0.153627 | -0.111372 | -0.103095 | -0.009460 |
| 46 | -0.173458 | -0.180158 | -0.057130 | -0.103198 |
| 47 | -0.208509 | -0.127679 | -0.149336 | -0.109289 |
| 48 | 0.096310 | 0.047927 | -0.024094 | -0.057018 |
| 49 | 0.044289 | 0.075486 | -0.008505 | -0.067635 |
| 50 | 0.076751 | 0.025560 | -0.066428 | -0.102991 |
| 51 | 0.025215 | 0.090417 | -0.058616 | -0.114284 |
| 52 | 0.125980 | 0.070078 | 0.016282 | -0.112355 |
| 53 | 0.070859 | 0.118988 | 0.001180 | -0.116359 |
| 54 | 0.097520 | 0.059219 | -0.026821 | -0.172850 |
| 55 | 0.048226 | 0.145459 | -0.050093 | -0.188853 |
| 56 | 0.007242 | -0.135796 | 0.147832 | -0.034080 |
| 57 | 0.012843 | -0.069616 | 0.077139 | -0.047909 |
| 58 | -0.050911 | -0.116323 | 0.082521 | -0.056362 |
| 59 | -0.039630 | -0.055678 | 0.036066 | -0.067992 |
| 60 | 0.042694 | -0.091527 | 0.150940 | -0.124225 |
| 61 | 0.029225 | -0.039401 | 0.071664 | -0.113665 |
| 62 | -0.025085 | -0.099013 | 0.074622 | -0.138674 |
| 63 | -0.031220 | -0.035717 | 0.020870 | -0.143376 |
| 64 | 0.040638 | 0.087903 | -0.049500 | 0.094607 |
| 65 | 0.026860 | 0.125924 | -0.103449 | 0.140882 |
| 66 | 0.075166 | 0.110186 | -0.115173 | 0.067330 |
| 67 | 0.036642 | 0.163193 | -0.188762 | 0.103724 |
| 68 | 0.028179 | 0.095124 | -0.053258 | 0.028900 |
| 69 | 0.002307 | 0.148211 | -0.096037 | 0.046189 |
| 70 | 0.072227 | 0.137595 | -0.095629 | 0.001339 |
| 71 | 0.033308 | 0.221480 | -0.152201 | 0.012125 |
| 72 | 0.003458 | -0.085112 | 0.041850 | 0.113836 |
| 73 | -0.040610 | -0.044880 | 0.029732 | 0.177011 |
| 74 | 0.011404 | -0.054324 | -0.012426 | 0.077815 |
| 75 | -0.042413 | -0.030930 | -0.034844 | 0.122946 |
| 76 | -0.002206 | -0.045698 | 0.050651 | 0.054886 |
| 77 | -0.041729 | -0.016110 | 0.048005 | 0.102125 |
| 78 | 0.013963 | -0.022204 | 0.001613 | 0.028997 |
| 79 | -0.030218 | -0.002052 | -0.004365 | 0.065343 |
| 80 | 0.299049 | 0.046260 | 0.076320 | 0.070784 |
| 81 | 0.250160 | 0.098440 | 0.012590 | 0.137479 |
| 82 | 0.254170 | 0.095310 | 0.018749 | 0.004288 |
| 83 | 0.218892 | 0.145554 | -0.035161 | 0.069784 |
| 84 | 0.303486 | 0.101424 | 0.135996 | -0.013096 |
| 85 | 0.262919 | 0.165133 | 0.077237 | 0.071721 |
| 86 | 0.319358 | 0.170283 | 0.054554 | -0.072210 |
| 87 | 0.272983 | 0.231181 | -0.014471 | 0.011689 |
| 88 | 0.134116 | -0.026693 | 0.161400 | 0.110292 |
| 89 | 0.100379 | 0.026517 | 0.086236 | 0.130478 |
| 90 | 0.144718 | -0.000895 | 0.093767 | 0.044514 |
| 91 | 0.114943 | 0.022145 | 0.035871 | 0.069193 |
| 92 | 0.122051 | 0.011043 | 0.192803 | 0.022796 |
| 93 | 0.079482 | 0.026156 | 0.117725 | 0.056565 |
| 94 | 0.124641 | 0.027387 | 0.122956 | -0.025369 |
| 95 | 0.090708 | 0.027357 | 0.064450 | 0.013058 |
| 96 | 0.159781 | -0.055202 | -0.090597 | 0.151598 |
| 97 | 0.084577 | -0.037203 | -0.126698 | 0.119739 |
| 98 | 0.192484 | -0.100195 | -0.162066 | 0.104148 |
| 99 | 0.114579 | -0.046270 | -0.219547 | 0.100067 |
| 100 | 0.153083 | -0.010127 | -0.086266 | 0.068648 |
| 101 | 0.088202 | -0.010515 | -0.102196 | 0.046281 |
| 102 | 0.164494 | -0.057325 | -0.132860 | 0.024093 |
| 103 | 0.109419 | -0.013999 | -0.169596 | 0.020412 |
| 104 | 0.039180 | -0.209168 | -0.035872 | 0.087949 |
| 105 | 0.012790 | -0.177723 | -0.129986 | 0.073364 |
| 106 | 0.045261 | -0.256694 | -0.088186 | 0.004212 |
| 107 | -0.005314 | -0.231202 | -0.191671 | -0.002628 |
| 108 | 0.037963 | -0.153227 | -0.045364 | 0.003322 |
| 109 | 0.030800 | -0.126452 | -0.114266 | -0.010414 |
| 110 | 0.044125 | -0.184146 | -0.081400 | -0.077341 |
| 111 | 0.029204 | -0.157393 | -0.172017 | -0.089814 |
| 112 | 0.393519 | -0.043228 | -0.111365 | -0.000740 |
| 113 | 0.289581 | 0.018928 | -0.123140 | 0.000713 |
| 114 | 0.311229 | -0.059735 | -0.198982 | -0.081664 |
| 115 | 0.258659 | 0.052505 | -0.211913 | -0.034928 |
| 116 | 0.300693 | 0.011381 | -0.083545 | -0.086683 |
| 117 | 0.214523 | 0.053878 | -0.101199 | -0.061018 |
| 118 | 0.253422 | 0.028496 | -0.156752 | -0.163342 |
| 119 | 0.199123 | 0.113877 | -0.166220 | -0.102584 |
| 120 | 0.249134 | -0.165135 | 0.028917 | 0.051838 |
| 121 | 0.156434 | -0.123708 | 0.017053 | 0.043043 |
| 122 | 0.214763 | -0.101243 | -0.005581 | -0.020703 |
| 123 | 0.140554 | -0.072067 | -0.015063 | -0.011165 |
| 124 | 0.241791 | -0.152048 | 0.106403 | -0.046857 |
| 125 | 0.142316 | -0.131899 | 0.054076 | -0.026485 |
| 126 | 0.206535 | -0.086116 | 0.046640 | -0.097615 |
| 127 | 0.129759 | -0.081874 | 0.004693 | -0.073169 |

### 附録I — HOC1..4 (DEC-026)

S01 Annex R p.140〜142 / S28 Annex G p.38..40。数値CORROBORATED。Cへの適用は§7.2のDERIVED_RULEでC3..6、超過係数0。

#### HOC1

| b5 | H1,1 | H1,2 | H1,3 | H1,4 |
| --- | --- | --- | --- | --- |
| 0 | 0.264108 | 0.045976 | -0.200999 | -0.122344 |
| 1 | 0.479006 | 0.227924 | -0.016114 | -0.006835 |
| 2 | 0.077297 | 0.080775 | -0.068936 | 0.041733 |
| 3 | 0.185486 | 0.231840 | 0.182410 | 0.101613 |
| 4 | -0.012442 | 0.223718 | -0.277803 | -0.034370 |
| 5 | -0.059507 | 0.139621 | -0.024708 | -0.104205 |
| 6 | -0.248676 | 0.255502 | -0.134894 | -0.058338 |
| 7 | -0.055122 | 0.427253 | 0.025059 | -0.045051 |
| 8 | -0.058898 | -0.061945 | 0.028030 | -0.022242 |
| 9 | 0.084153 | 0.025327 | 0.066780 | -0.180839 |
| 10 | -0.193125 | -0.082632 | 0.140899 | -0.089559 |
| 11 | 0.000000 | 0.033758 | 0.276623 | 0.002493 |
| 12 | -0.396582 | -0.049543 | -0.118100 | -0.208305 |
| 13 | -0.287112 | 0.096620 | 0.049650 | -0.079312 |
| 14 | -0.543760 | 0.171107 | -0.062173 | -0.010483 |
| 15 | -0.353572 | 0.227440 | 0.230128 | -0.032089 |
| 16 | 0.248579 | -0.279824 | -0.209589 | 0.070903 |
| 17 | 0.377604 | -0.119639 | 0.008463 | -0.005589 |
| 18 | 0.102127 | -0.093666 | -0.061325 | 0.052082 |
| 19 | 0.154134 | -0.105724 | 0.099317 | 0.187972 |
| 20 | -0.139232 | -0.091146 | -0.275479 | -0.038435 |
| 21 | -0.144169 | 0.034314 | -0.030840 | 0.022207 |
| 22 | -0.143985 | 0.079414 | -0.194701 | 0.175312 |
| 23 | -0.195329 | 0.087467 | 0.067711 | 0.186783 |
| 24 | -0.123515 | -0.377873 | -0.209929 | -0.212677 |
| 25 | 0.068698 | -0.255933 | 0.120463 | -0.095629 |
| 26 | -0.106810 | -0.319964 | -0.089322 | 0.106947 |
| 27 | -0.158605 | -0.309606 | 0.190900 | 0.089340 |
| 28 | -0.489162 | -0.432784 | -0.151215 | -0.005786 |
| 29 | -0.370883 | -0.154342 | -0.022545 | 0.114054 |
| 30 | -0.742866 | -0.204364 | -0.123865 | -0.038888 |
| 31 | -0.573077 | -0.115287 | 0.208879 | -0.027698 |

#### HOC2

| b6 | H2,1 | H2,2 | H2,3 | H2,4 |
| --- | --- | --- | --- | --- |
| 0 | -0.143886 | 0.235528 | -0.116707 | 0.025541 |
| 1 | -0.170182 | -0.063822 | -0.096934 | 0.109704 |
| 2 | 0.232915 | 0.269793 | 0.047064 | -0.032761 |
| 3 | 0.153458 | 0.068130 | -0.033513 | 0.126553 |
| 4 | -0.440712 | 0.132952 | 0.081378 | -0.013210 |
| 5 | -0.480433 | -0.249687 | -0.012280 | 0.007112 |
| 6 | -0.088001 | 0.167609 | 0.148323 | -0.119892 |
| 7 | -0.104628 | 0.102639 | 0.183560 | 0.121674 |
| 8 | 0.047408 | -0.000908 | -0.214196 | -0.109372 |
| 9 | 0.113418 | -0.240340 | -0.121420 | 0.041117 |
| 10 | 0.385609 | 0.042913 | -0.184584 | -0.017851 |
| 11 | 0.453830 | -0.180745 | 0.050455 | 0.030984 |
| 12 | -0.155984 | -0.144212 | 0.018226 | -0.146356 |
| 13 | -0.104028 | -0.260377 | 0.146472 | 0.101389 |
| 14 | 0.012376 | -0.000267 | 0.006657 | -0.013941 |
| 15 | 0.165852 | -0.103467 | 0.119713 | -0.075455 |

#### HOC3

| b7 | H3,1 | H3,2 | H3,3 | H3,4 |
| --- | --- | --- | --- | --- |
| 0 | 0.182478 | 0.271794 | -0.057639 | 0.026115 |
| 1 | 0.110795 | 0.092854 | 0.078125 | -0.082726 |
| 2 | 0.057964 | 0.000833 | 0.176048 | 0.135404 |
| 3 | -0.027315 | 0.098668 | -0.065801 | 0.116421 |
| 4 | -0.222796 | 0.062967 | 0.201740 | -0.089975 |
| 5 | -0.193571 | 0.309225 | -0.014101 | -0.034574 |
| 6 | -0.389053 | -0.181476 | 0.107682 | 0.050169 |
| 7 | -0.345604 | 0.064900 | -0.065014 | 0.065642 |
| 8 | 0.319393 | -0.055491 | -0.220727 | -0.067499 |
| 9 | 0.460572 | 0.084686 | 0.048453 | -0.011050 |
| 10 | 0.201623 | -0.068994 | -0.067101 | 0.108320 |
| 11 | 0.227528 | -0.173900 | 0.092417 | -0.066515 |
| 12 | -0.016927 | 0.047757 | -0.177686 | -0.102163 |
| 13 | -0.052553 | -0.065689 | 0.019328 | -0.033060 |
| 14 | -0.144910 | -0.238617 | -0.195206 | -0.063917 |
| 15 | -0.024159 | -0.338822 | 0.003581 | 0.060995 |

#### HOC4

| b8 | H4,1 | H4,2 | H4,3 | H4,4 |
| --- | --- | --- | --- | --- |
| 0 | 0.323968 | 0.008964 | -0.063117 | 0.027909 |
| 1 | 0.010900 | -0.004030 | -0.125016 | -0.080818 |
| 2 | 0.109969 | 0.256272 | 0.042470 | 0.000749 |
| 3 | -0.135446 | 0.201769 | -0.083426 | 0.093888 |
| 4 | -0.441995 | 0.038159 | 0.022784 | 0.003943 |
| 5 | -0.155951 | 0.032467 | 0.145309 | -0.041725 |
| 6 | -0.149182 | -0.223356 | -0.065793 | 0.075016 |
| 7 | 0.096949 | -0.096400 | 0.083194 | 0.049306 |

### 附録J — wR (DEC-040)

S01 Annex C p.81〜82。CONFIRMED。n外では0。

| n | wR(n) |
| --- | --- |
| -110 | 0.014873 |
| -109 | 0.017397 |
| -108 | 0.020102 |
| -107 | 0.022995 |
| -106 | 0.026081 |
| -105 | 0.029365 |
| -104 | 0.032852 |
| -103 | 0.036546 |
| -102 | 0.040451 |
| -101 | 0.044573 |
| -100 | 0.048915 |
| -99 | 0.053482 |
| -98 | 0.058277 |
| -97 | 0.063303 |
| -96 | 0.068563 |
| -95 | 0.074062 |
| -94 | 0.079801 |
| -93 | 0.085782 |
| -92 | 0.092009 |
| -91 | 0.098483 |
| -90 | 0.105205 |
| -89 | 0.112176 |
| -88 | 0.119398 |
| -87 | 0.126872 |
| -86 | 0.134596 |
| -85 | 0.142572 |
| -84 | 0.150799 |
| -83 | 0.159276 |
| -82 | 0.168001 |
| -81 | 0.176974 |
| -80 | 0.186192 |
| -79 | 0.195653 |
| -78 | 0.205355 |
| -77 | 0.215294 |
| -76 | 0.225466 |
| -75 | 0.235869 |
| -74 | 0.246497 |
| -73 | 0.257347 |
| -72 | 0.268413 |
| -71 | 0.279689 |
| -70 | 0.291171 |
| -69 | 0.302851 |
| -68 | 0.314724 |
| -67 | 0.326782 |
| -66 | 0.339018 |
| -65 | 0.351425 |
| -64 | 0.363994 |
| -63 | 0.376718 |
| -62 | 0.389588 |
| -61 | 0.402594 |
| -60 | 0.415727 |
| -59 | 0.428978 |
| -58 | 0.442337 |
| -57 | 0.455793 |
| -56 | 0.469336 |
| -55 | 0.482956 |
| -54 | 0.496640 |
| -53 | 0.510379 |
| -52 | 0.524160 |
| -51 | 0.537971 |
| -50 | 0.551802 |
| -49 | 0.565639 |
| -48 | 0.579470 |
| -47 | 0.593284 |
| -46 | 0.607067 |
| -45 | 0.620807 |
| -44 | 0.634490 |
| -43 | 0.648105 |
| -42 | 0.661638 |
| -41 | 0.675076 |
| -40 | 0.688407 |
| -39 | 0.701616 |
| -38 | 0.714692 |
| -37 | 0.727621 |
| -36 | 0.740390 |
| -35 | 0.752986 |
| -34 | 0.765397 |
| -33 | 0.777610 |
| -32 | 0.789612 |
| -31 | 0.801391 |
| -30 | 0.812935 |
| -29 | 0.824231 |
| -28 | 0.835267 |
| -27 | 0.846033 |
| -26 | 0.856516 |
| -25 | 0.866705 |
| -24 | 0.876589 |
| -23 | 0.886157 |
| -22 | 0.895400 |
| -21 | 0.904307 |
| -20 | 0.912868 |
| -19 | 0.921074 |
| -18 | 0.928917 |
| -17 | 0.936386 |
| -16 | 0.943474 |
| -15 | 0.950174 |
| -14 | 0.956477 |
| -13 | 0.962377 |
| -12 | 0.967867 |
| -11 | 0.972940 |
| -10 | 0.977592 |
| -9 | 0.981817 |
| -8 | 0.985610 |
| -7 | 0.988967 |
| -6 | 0.991884 |
| -5 | 0.994358 |
| -4 | 0.996386 |
| -3 | 0.997966 |
| -2 | 0.999096 |
| -1 | 0.999774 |
| 0 | 1.000000 |
| 1 | 0.999774 |
| 2 | 0.999096 |
| 3 | 0.997966 |
| 4 | 0.996386 |
| 5 | 0.994358 |
| 6 | 0.991884 |
| 7 | 0.988967 |
| 8 | 0.985610 |
| 9 | 0.981817 |
| 10 | 0.977592 |
| 11 | 0.972940 |
| 12 | 0.967867 |
| 13 | 0.962377 |
| 14 | 0.956477 |
| 15 | 0.950174 |
| 16 | 0.943474 |
| 17 | 0.936386 |
| 18 | 0.928917 |
| 19 | 0.921074 |
| 20 | 0.912868 |
| 21 | 0.904307 |
| 22 | 0.895400 |
| 23 | 0.886157 |
| 24 | 0.876589 |
| 25 | 0.866705 |
| 26 | 0.856516 |
| 27 | 0.846033 |
| 28 | 0.835267 |
| 29 | 0.824231 |
| 30 | 0.812935 |
| 31 | 0.801391 |
| 32 | 0.789612 |
| 33 | 0.777610 |
| 34 | 0.765397 |
| 35 | 0.752986 |
| 36 | 0.740390 |
| 37 | 0.727621 |
| 38 | 0.714692 |
| 39 | 0.701616 |
| 40 | 0.688407 |
| 41 | 0.675076 |
| 42 | 0.661638 |
| 43 | 0.648105 |
| 44 | 0.634490 |
| 45 | 0.620807 |
| 46 | 0.607067 |
| 47 | 0.593284 |
| 48 | 0.579470 |
| 49 | 0.565639 |
| 50 | 0.551802 |
| 51 | 0.537971 |
| 52 | 0.524160 |
| 53 | 0.510379 |
| 54 | 0.496640 |
| 55 | 0.482956 |
| 56 | 0.469336 |
| 57 | 0.455793 |
| 58 | 0.442337 |
| 59 | 0.428978 |
| 60 | 0.415727 |
| 61 | 0.402594 |
| 62 | 0.389588 |
| 63 | 0.376718 |
| 64 | 0.363994 |
| 65 | 0.351425 |
| 66 | 0.339018 |
| 67 | 0.326782 |
| 68 | 0.314724 |
| 69 | 0.302851 |
| 70 | 0.291171 |
| 71 | 0.279689 |
| 72 | 0.268413 |
| 73 | 0.257347 |
| 74 | 0.246497 |
| 75 | 0.235869 |
| 76 | 0.225466 |
| 77 | 0.215294 |
| 78 | 0.205355 |
| 79 | 0.195653 |
| 80 | 0.186192 |
| 81 | 0.176974 |
| 82 | 0.168001 |
| 83 | 0.159276 |
| 84 | 0.150799 |
| 85 | 0.142572 |
| 86 | 0.134596 |
| 87 | 0.126872 |
| 88 | 0.119398 |
| 89 | 0.112176 |
| 90 | 0.105205 |
| 91 | 0.098483 |
| 92 | 0.092009 |
| 93 | 0.085782 |
| 94 | 0.079801 |
| 95 | 0.074062 |
| 96 | 0.068563 |
| 97 | 0.063303 |
| 98 | 0.058277 |
| 99 | 0.053482 |
| 100 | 0.048915 |
| 101 | 0.044573 |
| 102 | 0.040451 |
| 103 | 0.036546 |
| 104 | 0.032852 |
| 105 | 0.029365 |
| 106 | 0.026081 |
| 107 | 0.022995 |
| 108 | 0.020102 |
| 109 | 0.017397 |
| 110 | 0.014873 |

### 附録K — Dual-tone frequencies (DEC-056)

S01 Table19 p.74。CONFIRMED。frequency単位Hz。ID5..122のsingle toneとinvalid範囲は§11に記載。

| ID | tone | frequency1 | frequency2 |
| --- | --- | --- | --- |
| 128 | DTMF “0” | 1336 | 941 |
| 129 | DTMF “1” | 1209 | 697 |
| 130 | DTMF “2” | 1336 | 697 |
| 131 | DTMF “3” | 1477 | 697 |
| 132 | DTMF “4” | 1209 | 770 |
| 133 | DTMF “5” | 1336 | 770 |
| 134 | DTMF “6” | 1477 | 770 |
| 135 | DTMF “7” | 1209 | 852 |
| 136 | DTMF “8” | 1336 | 852 |
| 137 | DTMF “9” | 1477 | 852 |
| 138 | DTMF “A” | 1633 | 697 |
| 139 | DTMF “B” | 1633 | 770 |
| 140 | DTMF “C” | 1633 | 852 |
| 141 | DTMF “D” | 1633 | 941 |
| 142 | DTMF “*” | 1209 | 941 |
| 143 | DTMF “#” | 1477 | 941 |
| 144 | KNOX “0” | 1162 | 820 |
| 145 | KNOX “1” | 1052 | 606 |
| 146 | KNOX “2” | 1162 | 606 |
| 147 | KNOX “3” | 1279 | 606 |
| 148 | KNOX “4” | 1052 | 672 |
| 149 | KNOX “5” | 1162 | 672 |
| 150 | KNOX “6” | 1279 | 672 |
| 151 | KNOX “7” | 1052 | 743 |
| 152 | KNOX “8” | 1162 | 743 |
| 153 | KNOX “9” | 1279 | 743 |
| 154 | KNOX “A” | 1430 | 606 |
| 155 | KNOX “B” | 1430 | 672 |
| 156 | KNOX “C” | 1430 | 743 |
| 157 | KNOX “D” | 1430 | 820 |
| 158 | KNOX “*” | 1052 | 820 |
| 159 | KNOX “#” | 1279 | 820 |
| 160 | Call Progress | 440 | 350 |
| 161 | Call Progress | 480 | 440 |
| 162 | Call Progress | 620 | 480 |
| 163 | Call Progress | 490 | 350 |

## 16. Source Traceability Matrix

全式・定数・tableの位置は `TRACEABILITY.md` のDEC-001〜115に列挙する。概略は次の通り。CONFIRMEDは資料記述の確認範囲に限定する。

| Requirement | Description | Source | Location | Confidence |
| --- | --- | --- | --- | --- |
| DEC-001/002 | 20 ms、72/49 bit、3600/2450 bps | S01 | §13 p.57 | CONFIRMED |
| DEC-009 | 49 bit parameter mapping | S01/S02 | Table15..18 / Table6 | CORROBORATED |
| DEC-012..015 | Golay/PN | S01 | §14.2..14.3 | CONFIRMED |
| DEC-016 | DIBIT36 permutation | S28 | Annex H p.41 | CONFIRMED、S01との差を保持 |
| DEC-018..021 | pitch/voicingの実行規則 | S01/S02/S28/S30 | AnnexL/M、S28 Eq5、S02 Eq1/2 | pitch INFERRED、table CORROBORATED、mixed mapping UNKNOWN |
| DEC-022..032 | gain/PRBA/HOC/Λ/M | S01/S02/S28 | §13.4 / S28 §4.3/4.4 | PRBA CONFIRMED、HOC復元 INFERRED |
| DEC-038..047 | noise/phase/PCM合成 | S01/S29 | S29 §11、Eq119/120/125/136 | 採用式CONFIRMED、出力契約SPEC_DECISION |
| DEC-048..054 | error/state | S01 | §14.5..14.7/AnnexA | CONFIRMED、tone/mute詳細UNKNOWN |
| DEC-089..091 | 全VM候補一致、履歴追跡、固定allUV上界 | S01/S28/S29 | §8.2/12.4、Eq112..116/共有合成 | FORMULA_DERIVED、ε4はUNKNOWNのまま |
| DEC-092/093 | tone構文/保護bit、後発補間方式の除外 | S01/S42 | Table19/20、後発Description/Claims | 構文導出、投票/PCMはUNKNOWN |
| DEC-094..098 | 独立測定のmode/errata/packet/PCM/status境界 | S03 | §4.4..6.11/Chapter10、本書§10.3/13.1 | host仕様CONFIRMED、未送信hex/adapter/PCM一致UNVERIFIED |
| DEC-099/100 | 後発tone検出と欧州decoder記述の適用限界 | S27/S43 | Description/Claims | 旧mixed/ε4/tone stateの訂正根拠は未取得 |
| DEC-101..105 | host別版照合/例の長さ検査/RC境界 | S03/S44/S45/S46 | §13.2、TEST_PLAN §7.5 | reference定義補強、bit接続/実機観測は未検証 |
| DEC-106..109 | marker優先分類/voice-layout診断値/AD LSB/全数検査 | S01/S28 | §3.1/11.2、TEST_PLAN §6.3 | 明示tone配置CONFIRMED、診断値FORMULA_DERIVED、PCM/stateはUNKNOWN |
| DEC-110..115 | nominal500Hz参照規則/全通常b1/共用章適用/停滞原因/ε4反例 | S01/S02/S28/S29/原依頼 | §6.4/8.3/12.5/14.1、TEST_PLAN §3.3/4.5 | 明示INFERRED profile、公式訂正/製品適合はUNVERIFIED |
| DEC-116..118 | 公開入口の限界と既存対応データ優先の調査 | S47/S39/EV-USER-001/試験契約 | §14.2、TEST_PLAN §7.6/7.7 | 実験計画、S48の実読結果は§14.3で更新 |
| DEC-119..123 | 対データ来歴/転置adapter/FEC差/PCM整合/識別力 | S48、S01/S28の既知bit/FEC定義 | §2.1/14.3、TEST_PLAN §7.8 | 対象データOBSERVED、PCM oracleはTHIRD_PARTY_ONLY |
| DEC-124..127 | mbelib参考使用/報告数の意味/既存DLL再現/実装差 | ユーザー指示/S49/S48、既存一次規則との比較 | §14.4、TEST_PLAN §7.9 | 第三者対照の再現、標準coreの置換ではない |
| DEC-128..131 | codec対象固定/拡張E4ZERO参照/tone差の実測/到達範囲 | ユーザー指定/S01/S49、本書契約 | §1/12.6/14.5、TEST_PLAN §7.10 | 正常参照域拡張、全特殊stateの完成は未成立 |
| DEC-132..139 | 特殊経路の一次再照合/第三者state実測/全event参照契約 | S01/S28/S29/S49/S50/S51、本書の明示選択 | §12.7/12.8/14.6、TEST_PLAN §7.11 | 全PC参照動作を定義、標準未記載/製品一致/独立実装は未確認 |

# Unresolved Issues

未解決事項の正本は `UNRESOLVED.md`。一次資料で解消したU-002/005/006/008/009、導出を固定したU-003/007、参照解釈を固定したU-010を区別して記録する。U-004のM500列規則も参照では固定済み、正式訂正/製品同定は未確認。

版0.13のHR-PUBLIC-ALLFRAMES-v1ではU-012/013の全event/全state/出力規約を参照選択として定義し、受理branchの実行判断をなくした。正式なPLC/tone内部動作、scale/配分/phase/tie/seedの全一致はUNKNOWN/UNVERIFIED。独立実装のparameter/PCM適合はU-014、別DCR transport/variantはU-001、法的出典と移植性能はU-015/016に残る。参照契約の定義済み状態を、製品適合や実装合格へ読み替えない。

全Half-Rate数値表は公開一次資料から取得済み。DCR差分表は存在自体もUNKNOWNで、値を作っていない。原本の未確認事項はそのまま残し、PC参照で採用する自由度の出典/設計判断だけを明記した。独立decoderコードは現段階の成果物に含まない。
