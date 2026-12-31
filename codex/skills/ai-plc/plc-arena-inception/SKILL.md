---
name: plc-arena-inception
description: 分解の前に、進め方の違う分解を3つほどと今の手順どおりの分解を並べ、本人が選ぶ。選んだ分解の表は本人の指定として /02-inception に渡す。企画・提案・検討など、進め方で成果が変わる仕事で使う。頼まれたときだけ動く。実装・修正・調査・運用では使わない。
---

# Codex adapter: plc-arena-inception

1. [Codex実行環境の読み替え](../references/codex-runtime.md)を読み、リポジトリルートの `.claude/skills/plc-arena-inception/SKILL.md` を最後まで読んで正本として使う。
2. 分解を出す AI と採点する AI は、1つずつ新しい sub-agent にする。渡すのは正本の「サブエージェントへの依頼文」だけで、会話の履歴を引き継がせない（full-history fork を使わない）。分解を出す sub-agent のモデルは全部同じにする。別の会社の AI に渡すのは、正本の手順4のとおり本人の OK を取ったときだけにする。sub-agent を使えないときは、正本の「限界」のとおり本人に伝えて聞く。
3. 質問は現在の tool schema の質問UIで行う。分解を選ぶ場面は、正本のとおり会話に一覧を出して記号で答えてもらう（RUL_plc_session §9.1 の3件ずつの段階選択にしない。正本の「守ること」の例外）。
