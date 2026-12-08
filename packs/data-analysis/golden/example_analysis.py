"""黄金样本：符合 data-analysis 规则的分析脚本示例。

数据源：sales_2024.csv；口径：订单金额（amount）按 region 汇总（order_id 去重）。
"""
from __future__ import annotations

import pandas as pd

df = pd.read_csv("sales_2024.csv")

# 1. 探查：形状 / 类型 / 缺失 / 重复
print(df.shape)
print(df.dtypes)
print("缺失：", df.isna().sum().to_dict())
print("重复：", df.duplicated().sum())

# 2. 缺失处理：缺失地区归为「未知」（显式声明，不静默丢弃）
df["region"] = df["region"].fillna("未知")

# 3. 聚合：显式时间范围 + 主键去重，防口径歧义
summary = (
    df.query("date >= '2024-01-01' and date <= '2024-12-31'")
    .drop_duplicates(subset=["order_id"])
    .groupby("region", as_index=False)["amount"]
    .sum()
)
print(summary)
