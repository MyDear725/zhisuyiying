# 智溯医影 · 多器官标注工作台演示

2026 年 12 月 6 日，本机集成版本。打开[开始标注](http://127.0.0.1:8076/annotation)，选择 OASIS 任务和病例 `oasis_0067_MR2_1`，选择一种整卷方法，点击「一键分割整例」。编辑页会在推理成功后自动打开。定位到冠状面第 97 片、标签 22 即可开始复核。回到「开始标注」选择另一种方法再次生成，在「这个病例的已有版本」可分别打开两次初稿。下表的版本号对应本机数据库。

| 打开已生成的初稿 | 影像与处理范围 |
| --- | --- |
| [左心房单框纠错，第 62 片](http://127.0.0.1:8076/annotation?tab=records&imaging_version=5&plane=axial&slice=62&label=1) | MSD la_007；原图 320×320×130。区域生长处理本片的一个 49×77 框。 |
| [左心房整卷，第 62 片](http://127.0.0.1:8076/annotation?tab=records&imaging_version=6&plane=axial&slice=62&label=1) | 同一例 MRI，MIC-DKFZ 发布的 nnU-Net v2，fold 0。 |
| [腹部 CT，肝脏](http://127.0.0.1:8076/annotation?tab=records&imaging_version=7&plane=axial&slice=46&label=6) | AMOS 0001；768×768×90，厚度 5 mm。TotalSegmentator 输出 AMOS 类 1–14。 |
| [同例腹部 CT，脾脏专用初稿](http://127.0.0.1:8076/annotation?tab=records&imaging_version=13&plane=axial&slice=46&label=1) | MONAI 3D U-Net 处理整卷，输出 AMOS 类 1。该例脾脏全卷 Dice 为 0.728777，TotalSegmentator 的同例同类为 0.936896。 |
| [胸部 CT，传统双肺初稿](http://127.0.0.1:8076/annotation?tab=records&imaging_version=12&plane=axial&slice=125&label=1) · [同例五肺叶合并初稿](http://127.0.0.1:8076/annotation?tab=records&imaging_version=15&plane=axial&slice=125&label=1) | MSD lung_053 的 252 层胸部 CT。两种方法都输出双肺轮廓。病例的 MSD 参考标的是原发病灶，无法用来评价双肺 Dice。 |
| [肺部 CT，原发病灶](http://127.0.0.1:8076/annotation?tab=records&imaging_version=8&plane=axial&slice=182&label=1) | MSD lung_053；512×512×252。nnU-Net v2，fold 1。 |
| [海马 MRI，前海马](http://127.0.0.1:8076/annotation?tab=records&imaging_version=9&plane=sagittal&slice=18&label=1) | MSD hippocampus_001，nnU-Net v2 双类。 |
| [腹部 MRI，多器官](http://127.0.0.1:8076/annotation?tab=records&imaging_version=10&plane=axial&slice=37&label=6) | AMOS 0507，TotalSegmentator MRI。 |
| [同例 OASIS，Bi-JROS 第 97 片](http://127.0.0.1:8076/annotation?tab=records&imaging_version=14&plane=coronal&slice=97&label=22) · [BRBS 第 97 片](http://127.0.0.1:8076/annotation?tab=records&imaging_version=16&plane=coronal&slice=97&label=22) | 两次独立的整卷推理。对照本地配对标签，在原始 160×192×224 网格上按 13 个前景类等权取均值，初稿 Dice 分别为 0.818849 和 0.787246。BRBS 使用团队以 ABIDE 图谱训练并在 OASIS 测试的冻结分割权重（seed 42、epoch 200）。这两个分数仅对应当前病例。 |

## 回看历史单框纠错实验

1. **打开左心房单框纠错**。页面应显示「轴位 · 第 62 / 130 片」和「1 · 左心房」。如果本机浏览器记住了上次位置，可用片号输入框跳到 62。
2. **说“这块少了一块”**，点击「本地解析意图」，或直接选「补漏标」。点击「用初稿的框复核」即可使用相同坐标。局部复核运行图割、查找适用条目，并输出逐区域的新增、删除与反证。
3. **对照得分**。本次有 16 个可操作区域。「预览全部可修改区域」用于复现全选实验；本片本类同一框内的 Dice 为 **0.44290 → 0.46600**。逐项取消勾选时分数随当前选择重算。切换「去多标」并在相同框上全选，得分为 **0.33526**。这些操作都只改变预览。
4. **演示保存和恢复**。选择要接受的区域，点击「接受并保存本片修改」。刷新后仍可预览前一片或后一片，在相邻切片分别生成建议。对外观证据不足的位置，助手会建议保留。修订历史可回退到 r0。已完成版本可派生新草稿，再继续编辑。

这例的目标切片和粗框由独立脚本根据参考标签模拟专家定位。选框规则预先固定为目标面积最大轴位片及外扩 20% 的包围盒。区域生长仅接收目标 MRI、粗框与种子，纠错只读取影像、草稿、邻片及任务规则，所有候选确定后才计算参考分。以上是当前切片、左心房、3773 个已覆盖像素的比较。

## 能从这轮实测得出什么

- **初稿性能按任务读数。** 单个公开病例上，左心房 nnU-Net v2 全卷 Dice 为 0.931205，肺原发病灶为 0.548330。腹部 CT 的 14 个覆盖类宏平均为 0.767065，腹部 MRI 的 13 个有分母类别宏平均为 0.740104。两种腹部模型均排除了定义不匹配的原生类 15。样本和统计口径各不相同。
- **纠错需要人选择。** 在 9 个扫描的 60 个配对条件中，全选后有 51 组前后 Dice 可比较，其中 6 升、13 降、32 平。逐区域看，536 个可操作区域有 294 个单独接受后增加错误像素。当前界面将待确认区域留给用户逐项勾选。尚无医生计时试验证明能减少几笔或节省多少时间。
- **知识的作用可核查。** 邻片空间项改变了 6/60 组候选。任务规则在受控合成案例中改变了图割结果，本轮实图同框对照中没有额外改变最终像素。来源检索是按结构、模态、任务与操作的本地检索。
- **视觉助手有独立实测。** 经同意、只用合成影像的真实 `qwen3-vl-plus` 调用通过了随机图像码、区域编号与证据引用检查。真实病例回放全部本地执行。本轮临床图像视觉增益尚待验证。

[逐病例和逐操作结果](review-ablation-v2.md) · [模型、数据和部署](../../config/datasets/review_tasks/README.md)
