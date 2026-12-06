# AMOS 腹部 CT 的两种整卷脾脏分割

`amos_0001` 的两个独立模型均从同一份 CT 自动生成整卷结果。比较 AMOS 原生标签 1（脾脏），网格为 768 × 768 × 90，间距为 0.5703125 × 0.5703125 × 5 mm。参考标注有 149,138 个脾脏体素。两套预测有 62,534 个体素的脾脏归属不同。

|方法|架构与来源|预测脾脏体素|FP|FN|整卷 Dice|实测用时|
|---|---|---:|---:|---:|---:|---:|
|MONAI 脾脏 CT|MSD Task09 训练的 3D 残差 U-Net|93,655|5,184|60,667|0.728777|21.71 s|
|TotalSegmentator CT|TotalSegmentator 全腹多器官模型，3 mm fast，提取原生类别 1|145,659|7,562|11,041|0.936896|33.79 s|

MONAI 在本例漏掉的脾脏体素更多。两个方法均使用冻结权重、完整 CT 和 GPU。参考来自 AMOS22 的 MedOtter 镜像；评分时核对单文件 SHA-256、空间仿射和形状。这是同一病例上的比较。MONAI 仅声明类别 1 的覆盖。[MONAI 模型和训练任务](https://huggingface.co/MONAI/spleen_ct_segmentation/blob/8c4da75225ff7cb30292729dd704cceccae5413c/docs/README.md) · [发布的推理配置](https://huggingface.co/MONAI/spleen_ct_segmentation/blob/8c4da75225ff7cb30292729dd704cceccae5413c/configs/inference.json) · [TotalSegmentator](https://github.com/wasserth/TotalSegmentator)

## 复现

配置 `ZSYY_MONAI_PYTHON` 为安装 PyTorch、MONAI、nibabel 的 Python 可执行文件。实测环境为 PyTorch 2.7.0+cu126、MONAI 1.5.2、RTX 4060 Laptop。将 `ZSYY_MONAI_SPLEEN_WEIGHTS` 指向发布版 `model.pt`，其 SHA-256 为 `502c312893994ec071a85c4f2e7d83a43f7789969faa73dae62f1291177f50fe`。[固定版本的权重](https://huggingface.co/MONAI/spleen_ct_segmentation/resolve/8c4da75225ff7cb30292729dd704cceccae5413c/models/model.pt)

在工作台导入 AMOS CT 后，两种方法均可直接运行。以下命令使用已登记的病例和当前应用的数据目录；推理与评分在独立进程运行。

```powershell
python scripts/verify_amos_spleen.py infer $caseId monai_spleen_ct $outDir
python scripts/verify_amos_spleen.py infer $caseId totalsegmentator_ct $outDir
python scripts/verify_amos_spleen.py score $ctPath $referencePath $referenceSha "$outDir/monai_spleen_ct.json" "$outDir/totalsegmentator_ct.json"
```

MONAI 按发布配置重建 RAS 空间，重采样至 1.5 × 1.5 × 2 mm，强度裁剪到 −57 至 164 HU。96³ 滑窗采用 50% 重叠和均匀融合。为适应显存，单次批量取 1。将连续概率反变换回原图后取 argmax。模型载入使用严格参数匹配和固定 SHA-256；整个流程不联网。
