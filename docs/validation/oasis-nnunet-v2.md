# OASIS 本地标签的 nnU-Net v2 配置

方法 ID 为 `nnunet_v2_oasis`，在 `oasis_local` 任务中以全监督整卷方法显示。输入一份单通道脑 MRI，无需框或种子。当前交付没有经过核实、覆盖该本地协议的 nnU-Net 权重，方法卡显示不可用。其真实分割质量及耗时待评测。

## 可接入的发布包

使用权重提供方导出的 nnU-Net v2 `3d_fullres` 模型目录，保留 `plans.json`、`dataset.json` 及 `fold_N/checkpoint_final.pth`。运行环境须安装导出该网络的兼容 nnU-Net v2、PyTorch、SimpleITK 和依赖。训练标签字典使用连续的网络编号 0–13，输出端经登记映射还原成 OASIS 本地编号。整卷预处理、滑窗融合、概率重采样、裁剪恢复及几何验证使用项目已有的 nnU-Net 推理路径。[nnU-Net 官方推理文档](https://github.com/MIC-DKFZ/nnUNet/blob/master/documentation/how_to_use_nnunet.md)

在导出目录旁放置一份由协议审核者核实的 JSON 发布清单（与 `plans.json` 同目录）。需要以下字段。

|字段|内容|
|---|---|
|`task_id` 和 `label_schema_id`|`oasis_local` 和 `oasis_local_v1`|
|`training_dataset`|原始训练计划及 checkpoint 中登记的数据集名称。支持协议匹配且使用自定义名称的发布，例如 `Dataset731_BrainSegMR`。|
|`model_source`|可复查的模型发布版本、模型卡链接或本地归档编号。|
|`mapping_source`|把该训练发布的结构定义绑定到本地 OASIS Testseg 字典的协议章节、交叉映射文件及版本或有记录的人工核验来源。|
|`fold`|此发布使用的整数折号。|
|`sha256`|以 `plans.json`、`dataset.json` 和 `fold_N/checkpoint_final.pth` 为键，值为核实归档的 SHA-256。|
|`labels`|14 个对象。每个对象含整数 `network_id`、训练字典中的原始 `training_label` 名称和本地整数 `native_id`。背景行是 `{"network_id":0,"training_label":"background","native_id":0}`。|

本地前景编号为 **1、11、22、33、44、46、47、48、49、50、51、52、55**。按可追溯标注协议核对每个结构的定义及左右侧，再填写逐项对应关系。网络输出的排序、类别总数和数据集名称本身无法确定此表。

## 运行设置与验证

- `ZSYY_NNUNETV2_PYTHON` 指向可用的 nnU-Net v2 Python 环境。
- `ZSYY_OASIS_NNUNET_MANIFEST` 指向上述清单的绝对路径。
- `ZSYY_OASIS_NNUNET_MANIFEST_SHA256` 填写审核时独立记录的清单 SHA-256。模型发布更新后重新核对字典与摘要。

方法目录先核对清单、三个发布文件、MRI 通道、网络编号及与本地编号的完整一一映射，并在隔离进程读取受信任 checkpoint。其内嵌训练计划、训练字典、通道、配置及折号须与发布包一致，网络参数须可严格载入。核验通过后才开放选择。推理回执包含模型与映射来源、清单及权重摘要、实际折号、原生编号映射、物理间距、滑窗和逆变换。

专项测试覆盖未配置、跨任务模型、漏类、标签名冲突、通道不符、权重或清单被改动、checkpoint 内嵌字典不匹配及未登记的输出编号。

```powershell
python -m pytest backend/tests/test_oasis_nnunet.py -q
```
