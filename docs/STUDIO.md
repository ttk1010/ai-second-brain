# ASB Studio

Claude と話してノートの中身を詰め、そのまま生成し、同じ画面で読んで直せるページです（Claude の Artifact）。
判断の理由は [ADR 0017](adr/0017-asb-studio-artifact.md)、ほかの経路との違いは [GENERATION_ROUTES.md](GENERATION_ROUTES.md)。

## 仕組み

```
Artifact（studio/index.html）  会話・制作メモ・閲覧
   │ 依頼を保存し、スケジュールタスクを起動
Claude Code のセッション（毎回新規） asb-studio スキル → scripts/studio_relay.py
   │ claude/asb-job-<id> ブランチを push
asb-vault の GitHub Actions     infra/asb-studio.yml → asb-job（backend/studio/）
   │ ノートとイラストを asb-vault の main に push
同じセッションが Artifact に写しを戻す
```

正本は asb-vault です。Artifact の中身は表示用の写しで、「整理」→「取り込む」でいつでも揃え直せます。

## 準備（初回だけ）

1. `infra/asb-studio.yml` を asb-vault の `.github/workflows/asb-studio.yml` に置く
2. asb-vault の **Settings → Secrets and variables → Actions** に `OPENAI_API_KEY` を登録する
   （Vault への書き込みは標準のトークンで行うため、PAT は不要）
3. `studio/index.html` を Artifact として作り、`sample`（webSearch）・`db`・`assets`・
   `mcp`（Claude Code Remote の `fire_trigger`）を宣言する
4. 時刻なしのスケジュールタスク（毎回新しいセッションで動く形）を作り、その ID をページの `TRIGGER` に入れる。
   タスクの設定（claude.ai/code/routines）で、リポジトリに asb-vault と ai-second-brain を追加する

ノートの全文が入るので、**Artifact は共有しないでください**。

## 費用の上限

依頼には必ず `max_images` が付き、`asb-job` はその回数を超えてイラストを依頼しません
（失敗した回も数えます）。`asb-job` に渡せる依頼の種類は `backend/studio/job.py` にあります。

## うまくいかないとき

| 表示 | すること |
|---|---|
| 裏方を起動する許可がありません | 表示された文を Claude Code に送る（同じ依頼が動く） |
| Secrets に OPENAI_API_KEY がありません | 準備の 2 |
| 裏方が asb-vault につながっていません | 準備の 4 |
| しばらく返事がありません | スケジュールタスクの実行記録を見て、「もう一度」 |

## 画面を直すとき

`node studio/check.mjs` が、偽の Claude と保存先で一通り操作し、スクリーンショットを
`.studio-work/shots/` に残します。課金はありません。
