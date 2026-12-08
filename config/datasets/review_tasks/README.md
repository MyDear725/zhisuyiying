# 单影像任务与冻结模型

`catalog.json` 的每个条目指定模态、序列、原生类别、切面和方法。NIfTI 不可靠地标识扫描部位或序列，导入回执将其来源记录为用户选择的任务。每份目标保留原始 NIfTI、SHA256、原始和 RAS 体素仿射以及两者的整数轴变换。无参考的导入不生成 GT 标签。图像进入模型时使用单独的只读影像加载器。

区域生长使用当前切面的半开框和显示像素坐标。显式前景点和背景点优先，省略时分别取框中心和角点。回执保留实际用到的种子。只有该标签对应的框内像素有结果，其他类别、框外及邻片均未运行。互斥类发生重叠时比较归一化外观距离和种子距离，独立通道保留重叠。全监督模型覆盖全卷中自己声明的类别。

## 运行环境和来源

工作台的「一键分割整例」列出无需画框或种子的整卷方法。传统双肺方法在胸部 CT 内用 HU 阈值排除高密度组织，在身体轮廓中筛选三维连通的肺野，再复原至原图。重度实变、胸腔积液和视野截断会影响这种基线。传统肺分割思路可参考 [Hu 等人的研究](https://pubmed.ncbi.nlm.nih.gov/11437109/)。

OASIS 还可选本地 BRBS 分割网络，训练时使用 ABIDE 图谱，部署时只向冻结网络提供目标 MRI。请配置符合训练协议的源码、推理环境和分割权重。腹部 CT 的脾脏专用模型与 OASIS 专用 nnU-Net 各有独立的安装说明。[BRBS 作者仓库](https://github.com/YutingHe-list/BRBS) · [AMOS 脾脏模型与实测](../../../docs/validation/amos-spleen-comparison.md) · [OASIS nnU-Net 配置](../../../docs/validation/oasis-nnunet-v2.md)

后端环境只需本项目依赖。冻结模型通过单独的 Python 解释器进程执行，模型安装后可离线运行。以下命令中的路径按部署位置替换。真实运行采用 NVIDIA RTX 4060 Laptop 8 GiB、PyTorch 2.7.0 CUDA 12.6、NumPy 1.26.4、Python 3.12。

| 方法 | 运行环境 | 文件与来源 |
|---|---|---|
| OASIS Bi-JROS 直接分割 | 现有 `ZSYY_MODEL_PYTHON`、`ZSYY_BIJROS_SOURCE`、`ZSYY_BIJROS_CHECKPOINT` | 沿用已有 160×192×224、RAS、1 mm 本地预处理和 14 类编号。原始编号的结构名按本地提供者登记。 |
| OASIS BRBS 直接分割 | `ZSYY_BRBS_SOURCE`、`ZSYY_BRBS_CHECKPOINT`、`ZSYY_BRBS_PYTHON`（默认使用 `ZSYY_MODEL_PYTHON`） | 项目组少样本复现实验 `brbs_atlas_abide_seed42_corrected_20260820`，训练图谱为 ABIDE，原实验测试集为 `oasis_test`。当前推理只向 `UNet_seg` 传入目标脑 MRI。 [BRBS 作者源码](https://github.com/YutingHe-list/BRBS) |
| MSD nnU-Net v2 | `ZSYY_NNUNETV2_PYTHON`、`ZSYY_NNUNETV2_WEIGHTS` | 权重根目录包含 Dataset002_Heart、Dataset006_Lung、Dataset004_Hippocampus。使用官方 PlainConvUNet 的 3d_fullres 配置，单 fold，关闭镜像增强；心和肺所选示例分属该 fold 验证集。[心脏](https://huggingface.co/MIC-DKFZ/nnUNet_msd-heart) · [肺](https://huggingface.co/MIC-DKFZ/nnUNet_msd-lung) · [海马](https://huggingface.co/MIC-DKFZ/nnUNet_msd-hippocampus) |
| MSD nnU-Net v1 可选 | `ZSYY_NNUNET_PYTHON`（nnunet 1.7.1 与 CUDA）、`ZSYY_NNUNET_WEIGHTS` | 根目录应包含 `3d_fullres/Task002_Heart/nnUNetTrainerV2__nnUNetPlansv2.1/plans.pkl` 及 fold_0 的 `model_final_checkpoint.model`、`model_final_checkpoint.model.pkl`。肺和海马采用发布包中的对应任务目录。此旧版加载器用于部署者预装的发布权重。[官方 v1 档案](https://zenodo.org/records/4003545) |
| AMOS CT 和 MRI | `ZSYY_TOTALSEG_PYTHON`、`ZSYY_TOTALSEG_WEIGHTS` | TotalSegmentator 2.8.0 的 total / total_mr、fast 3 mm 单 fold。权重根目录包含解压后的 Dataset297 或 Dataset852。CT、MRI 各从官方类表按名称映射为 AMOS 类 1–14。原生 15 是前列腺或子宫的复合协议，记录为未覆盖。派生双肾仅映射 2 与 3。[CT 权重](https://github.com/wasserth/TotalSegmentator/releases/download/v2.0.0-weights/Dataset297_TotalSegmentator_total_3mm_1559subj.zip) · [MRI 权重](https://github.com/wasserth/TotalSegmentator/releases/download/v2.5.0-weights/Dataset852_TotalSegMRI_total_3mm_1088subj.zip) · [模型类表](https://github.com/wasserth/TotalSegmentator/blob/v2.8.0/totalsegmentator/map_to_binary.py) |

### MSD v2 安装

在独立解释器中安装与本机驱动匹配的 PyTorch，随后运行 `python -m pip install nnunetv2==2.8.1 safetensors "numpy<2" SimpleITK==2.5.3`。用 Hugging Face CLI 获取对应 fold 的公开 checkpoint 与计划文件。下面为 PowerShell 示例。

```powershell
$weightRoot = 'E:/models/msd-v2'
$trainer = 'nnUNetTrainer__nnUNetPlans__3d_fullres'
$releases = @(
  @('heart', 'Dataset002_Heart', 0, 'd4cbdf8c1b3fea2339b2647673994458ca11ffe5'),
  @('lung', 'Dataset006_Lung', 1, '583a9ce1f8ca59023671a367c09a83595a075b83'),
  @('hippocampus', 'Dataset004_Hippocampus', 0, '8ae0a40d04264b3f47acb769506a0a6d7ad4b79b')
)
foreach ($release in $releases) {
  $name, $dataset, $fold, $revision = $release
  $dir = "$dataset/$trainer"
  hf download "MIC-DKFZ/nnUNet_msd-$name" --revision $revision --local-dir $weightRoot --include "$dir/plans.json" "$dir/dataset.json" "$dir/fold_$fold/checkpoint_final.safetensors"
}
$env:ZSYY_NNUNETV2_WEIGHTS = $weightRoot
$env:ZSYY_NNUNETV2_PYTHON = 'E:/models/msd-runtime/Scripts/python.exe'
```

方法目录验证权重、计划、标签表的固定 SHA256。执行时按原存储轴顺序读入模型，使用配套预处理与滑窗推理，逆变换回原图，并记录输入输出空间、模型间距、裁剪、补边和耗时。心脏及肺模型每个约 62 MB，海马约 12 MB。

### AMOS 运行环境

在另一个独立解释器中安装 `python -m pip install TotalSegmentator==2.8.0 nnunetv2==2.6.2 "numpy<2" pyarrow==18.1.0 SimpleITK==2.5.3`。将表中 CT 或 MRI 官方压缩包解压至同一个权重根目录，设置上述两个环境变量。模型运行进程使用临时配置，关闭 TotalSegmentator 使用统计。初稿生成前检查本地权重，导入、推理和复核均无需上传体数据。

## 数据与评估范围

MSD 使用 CC BY-SA 4.0，AMOS22 官方发布为 CC BY 4.0。单次导入不推断受试者身份。旧 OASIS 数据以本地衍生协议和提供者权限使用。MSD 心、肺各使用一例公开训练集内对应模型 fold 的验证病例，不能据此给出独立临床性能结论。AMOS 原图、参考、模型均在仓库外。引用样本应按原发布许可署名。[MSD 数据论文](https://doi.org/10.1038/s41467-022-30695-9) · [AMOS22 官方发布](https://zenodo.org/records/7262581)


## 已测单例

下表为同一病例上的真实运行。整卷 Dice 仅计有分母且该模型覆盖的目标类。传统列记录单切面固定框内区域生长的前景像素数，框、覆盖及其独立评分见 [逐例回执](measured_cases.json)。用户未指定的固定框仅用于测试操作流程；其中多例框落在目标之外。参考影像仅进入运行结束后的独立测量。耗时包含各模型启动开销。

| 部位和病例 | 原图模态 | 区域生长前景 | 冻结模型 | 整卷 Dice | 设备 | 推理秒数 |
|---|---|---:|---|---:|---|---:|
| OASIS 0067 MR2-1 | 脑 MRI | 205 | Bi-JROS 直接解码 | 0.8188 | GPU | 3.77 |
| MSD hippocampus_001 | 海马 MRI | 9 | nnU-Net v2 前/后亚区 | 0.9704 | GPU | 6.61 |
| MSD la_007 | 心脏 MRI | 175 | nnU-Net v2 左心房 | 0.9312 | GPU | 12.04 |
| MSD lung_053 | 胸部 CT | 90 | nnU-Net v2 肺肿瘤 | 0.5483 | GPU | 72.81 |
| AMOS 0001 | 腹部 CT | 8,973 | TotalSegmentator 3 mm | 0.7671，14 类 | GPU | 33.79 |
| AMOS 0507 | 腹部 MRI | 584 | TotalSegmentator MR 3 mm | 0.7401，13 类 | CPU | 20.83 |

AMOS MRI 膀胱在此例预测和参考中均为空。两例腹部的原生 15 号类均未计入模型覆盖。OASIS 训练与测试是否重叠未核实。MSD v1 旧版权重在本次传输期间未取得完整 checkpoint，此表只列实际完成的运行。

肾并集任务可从同模态、同一原图运行。左、右肾原始类仍分别留在原生任务中；并集输出单独保存为 1 号前景。

## BRBS 全脑推理复核

BRBS 使用本地复现实验 seed 42、epoch 200 的 `best_Seger_epoch_200.pth`（23,566,526 字节，SHA-256 为 `2fbd0b3e761dcdf0b73e44e2d03376b367d6b941d061369bba92eb95fd90f3ea`）。源码目录应含该实验的 `models/UNet.py` 和 `utils/STN.py`。方法列表先核对源码、权重摘要，再在指定解释器中严格载入全部 74 个参数与缓冲区条目。归档中三个以 OASIS 图谱训练的最佳权重副本均已截断。

直接推理在整幅 RAS 图像上执行线性重采样和强度归一化，将 128³ 网络的 argmax 输出按最近邻回到输入尺寸，然后恢复本地标签编号。原始 160×192×224、1 mm 和实验保存的 128³、1.25×1.5×1.75 mm 两种网格已核验。参考标签只用于事后评分。

| OASIS 扫描 | 原始网格 13 类等权 Dice | 原始网格前景微平均 Dice |
|---|---:|---:|
| 0067 MR2-1 | 0.7872 | 0.8094 |
| 0067 MR3-1 | 0.7768 | 0.7931 |
| 0139 MR1-3 | 0.8034 | 0.8213 |

三次扫描来自两个受试者编号，均属于原实验的 OASIS 测试集。其中 0067 MR2-1 的原始影像和归档 128³ 影像经当前适配器得到逐体素相同的网络输出。与原实验归档预测相比，当前输出在 2,097,152 个体素中有 41 个类别不同。
