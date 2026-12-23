# LWIN (Liv-ex) ライセンス確認メモ

- 確認日: 2026-12-23（データ本体も同日取得済み。下記「取得状況」参照）
- 出典: https://www.liv-ex.com/lwin/
- ライセンスページ: https://www.liv-ex.com/lwin-creative-commons-licence/
- ダウンロードページ: https://www.liv-ex.com/lwin-database-download/

## 確認した条件（確認時点）
- 公式ライセンスページは Creative Commons Attribution（CC BY）の要約文面で、
  「共有（複製・再配布）」と「翻案（商用含む）」が自由で、条件は帰属表示
  （適切なクレジット、ライセンスへのリンク、変更の明示）と追加制限の禁止のみ。
- 旧版にあったとされる制限条項（非商用・再配布制限等）は、確認時点の公式
  ライセンスページには見当たらない。CC BY 4.0 相当として扱う。
- 公式ページは「20万件超のワイン・スピリッツ」「無料でダウンロード可能」
  「Creative Commons licence のもとで常に無料」と明記している。

## 判定
- 商用利用: 可。再配布（変換後JSONの同梱・静的配信）: 帰属表示を条件に可。
- ライセンスは Creative Commons Attribution 4.0 International (CC BY 4.0)。
  取得時に別の条件が提示された事実はない。

## 取得状況（2026-12-23 取得済み）
- 取得日: 2026-12-23。取得方法: 公式ダウンロードページ
  https://www.liv-ex.com/lwin-database-download/ のフォーム経由。
- 取得ファイル: raw/lwin.xlsx（213,153行、22列）。変換後 data/wine.json は
  STATUS=Live かつ TYPE が Wine / Fortified Wine の185,968件を収録
  （Spirit / Other / Cider / Beer と Combined / Deleted は除外）。
- 加工内容: 照合に要る項目のみ選別（辞書ID、表示名、生産者、ワイン名、
  産地、サブリージョン、国ISOコード、色、スタイル、格付け）。
  価格・評価・レビューは元データにも含まれず、収録していない。

## 設定画面用 帰属表示文案
> ワインの銘柄データは Liv-ex の LWIN データベース (https://www.liv-ex.com/lwin/) を
> Creative Commons Attribution 4.0 International (https://creativecommons.org/licenses/by/4.0/)
> のもとで、項目選別等の加工を行って利用しています。Liv-ex による公認・提携ではありません。
