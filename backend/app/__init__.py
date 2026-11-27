"""智溯医影后端。

本服务的数值计算都是小矩阵运算；在多核机器上 BLAS 默认多线程反而会因线程调度严重变慢
（实测 144 核机器上慢约 80 倍），因此在导入 numpy 之前把线程数默认设为 1（可用环境变量覆盖）。
"""
import os

for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")
