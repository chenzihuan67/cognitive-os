# 按文件大小配对的第二组公开视频

[第一组保留原结果](SCENE-HOLDOUT.md) · [脱敏汇总](SCENE-PAIRS.json) · [只含公开编号和文件摘要的清单](scene_pairs.json)

第一组按大小优先时只选到了居室。看到这个结果之后才设计本次补测，两个分母各为 32。继续使用 [Perception Test](https://github.com/google-deepmind/perception_test) 的公开验证集，Copyright 2022 DeepMind Technologies Limited，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 选择子集、整理编号和散列、计算汇总。没有发布原片。

- 排除上一轮 208 个编号和第一组 32 个新编号。沿用相同的格式与大小约束，先取最小的 16 个可用厨房片段，每段匹配一份文件大小最接近且未占用的居室视频。同大小按第一组固定散列顺序。大小差中位数 8,863 字节，最大 31,109 字节。只用已公开地点答案做分层。先固定名单再取片，范围请求共 118,585,474 字节，无替补。文件大小相近不保证物体、构图或拍摄者相互独立。
- 用与第一组相同的 22 个教学来源和 10 个反例，重验原片并复用特征。新目标各五帧，两个本地编码器。保留四类候选，即使室外和浴室本次都没有真值。与第一组相同，先封存建议及附加文字基线，复算后评分。额外的逐一缺席对照在本组评分前登记。没有从两组结果里挑选阈值或更换模型。

## 结论

**两个模型和两种判断方式会一起认错。** 仅用文字提示，双模型共同给出的 27 个答案里，26 个为厨房，1 个为浴室。普通复核给出 12 条建议，3 个错误全是把居室认成厨房。这 3 次文字对照也给出了相同的错误答案。严格复核仍保留这 3 个错误，另外放弃了 3 个正确回答。不能根据两路一致就直接写入项目。

各格为正确 / 错误 / 暂缓。无不可评分样本。这里的暂缓不计正确。

| 双编码器 | 居室 16 段 | 厨房 16 段 | 合计 32 段 |
|---|---|---|---|
| 附加对照，仅用文字提示 | 0 / 11 / 5 | 16 / 0 / 0 | 16 / 11 / 5 |
| 五帧类别均值居中 | 5 / 6 / 5 | 8 / 2 / 6 | 13 / 8 / 11 |
| 普通复核 | 2 / 3 / 11 | 7 / 0 / 9 | 9 / 3 / 20 |
| 严格复核 | 1 / 3 / 12 | 5 / 0 / 11 | 6 / 3 / 23 |
| 普通复核加反例 | 1 / 3 / 12 | 7 / 0 / 9 | 8 / 3 / 21 |
| 严格复核加反例 | 1 / 3 / 12 | 5 / 0 / 11 | 6 / 3 / 23 |

普通复核相对文字提示纠正了一次错误，补答了一次原本暂缓的问题，同时放弃了 9 个原本正确的回答。另有 7 个原本错误的回答改为暂缓。它能帮助部分样本，不能据此认定整体识别能力提高。

- 本批新算 320 个图像特征。160 个取帧时点与独立封包时钟相符。五种规则共 160 个结果经独立矩阵算法重算、交换编码器、反转反例顺序和分为四批再合并后完全一致。两个编码器的池化余弦最大值分别约 0.9786、0.9851。未命中跨角色五帧特征重复检查。
- 各移除一个教学来源，22 种条件。严格加反例共 1 次从暂缓变为错误，23 次从错误变为暂缓，14 次从正确变为暂缓。各移除一个反例，10 种条件，严格加反例结果不变，普通加反例有 1 次从暂缓变为正确。独立复算全部 5,120 个判断。计数的单位是目标与移除条件的组合。
- 这两组观察都提示要继续检查居室与厨房混淆。不能仅凭标签与特征判断是背景、物体还是数据标注造成误判。后续应另选独立来源，提前固定场景分层、错误代价和暂缓代价。两个已揭晓的集合仅适合回归，不再用作未见过的测试集。

## 如何复算配对组

本段采用 `4e8f709` 的实验级函数，仅替换已固定的目标集合。把代码保存到仓库以外的本地 `paired.py`，以仓库根目录为当前目录。与第一组一样需要受信任的 Linux 视听环境、指定的权重、本地公开原片及官方地点题标注。新建单独的工作目录，不能混用两组的预测记录。若工作目录已有这 32 份教学和反例的合法特征，测量会核对原片再复用。

```python
"""Paired public subset. No changes to scene rules."""

import sys
import json
from pathlib import Path
from media_lab.portable import read, digest, require, unique
from project_lab import scene_holdout as s


def paired(manifest):
    raw = read(manifest)
    require(
        digest(raw.replace(b"\r\n", b"\n").rstrip(b"\n"))
        == "94e6ddd85b7b5752389ed61949a254857b73098edcb8c874e79f1cfbe4eedc22"
    )
    targets = json.loads(raw, object_pairs_hook=unique)
    cfg = s.plan()
    require(set(targets).isdisjoint(cfg["targets"]))
    require(set(targets.values()).isdisjoint(cfg["targets"].values()))
    cfg["targets"] = targets
    s.sources(cfg)
    return cfg


if __name__ == "__main__":
    s.video.confine()
    stage, manifest, work, *args = sys.argv[1:]
    cfg = paired(Path(manifest))
    root = Path(work)
    if stage == "measure":
        clips, models = map(Path, args)
        paths = {k: (clips / (k + ".mp4"), h, None) for k, h in s.sources(cfg).items()}
        print(s.video.measure(root, paths, models))
    elif stage == "predict":
        seal, rows = s._trial(root, cfg, create=True)
        print(json.dumps(dict(seal=seal, targets=len(rows))))
    elif stage == "score":
        key, seal = args
        check, rows = s._trial(root, cfg, create=False)
        require(check == seal)
        answers = read(Path(key), 16 << 20)
        require(digest(answers) == s.pt.plan()["annotation"])
        doc = json.loads(answers, object_pairs_hook=unique)
        require(
            all(
                s._answer(doc[k]) == v
                for role in ("teachers", "controls")
                for k, v in cfg[role].items()
            )
        )
        truth = {k: s._answer(doc[k]) for k in rows}
        require(sorted(truth.values()) == [0] * 16 + [1] * 16)
        print(
            json.dumps(
                dict(
                    seal=seal,
                    targets=len(rows),
                    methods=s.tally(rows, truth),
                    represented_classes=2,
                )
            )
        )
    else:
        raise SystemExit("use measure, predict or score")
```

```bash
MANIFEST=project_lab/scene_pairs.json
PYTHONPATH="$PWD" python -B "$REPLAY" measure "$MANIFEST" "$PAIR_WORK" "$CLIPS" "$MODELS"
PYTHONPATH="$PWD" python -B "$REPLAY" predict "$MANIFEST" "$PAIR_WORK" > "$PAIR_WORK/seal.json"
SEAL=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["seal"])' "$PAIR_WORK/seal.json")
PYTHONPATH="$PWD" python -B "$REPLAY" score "$MANIFEST" "$PAIR_WORK" "$ANSWERS" "$SEAL"
```

`REPLAY` 为上面代码的本地保存路径。主表与附加对照的范围和第一组一致。仅复算主表无需额外的文字向量。只用本机已经核验的公开输入。输入、特征或预测不匹配时应停止评分。
