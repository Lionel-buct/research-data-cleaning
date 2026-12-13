# 最小调用示例（示意，非正式案例结果）

> 本文件所有输入与输出均为**示意示例**，用于说明 Skill 的接口与完整使用流程；
> 不冒充任何正式案例结果。正式案例输入与输出契约以平台 `/input/case.json` 为准。

## 1. 输入（示意）

`/input/case.json`（节选）：

```json
{
  "case_id": "case-demo-000",
  "task": "清洗转写的汇总表，处理缺失/异常/重复/单位，并输出质量报告",
  "input_files": ["data/table1.csv"],
  "dictionary": "data/dictionary.md",
  "qc_rules": "data/qc_rules.md",
  "workorder": "data/workorder.md",
  "output_contract": ["case_id", "status", "cleaned_table", "quality_report",
                       "consistency_check", "change_records", "uncertainty"]
}
```

`data/table1.csv`（示意，含编码/单位/缺失/重复故障）：

```csv
sample_id,conc_mgL
A-001,1.20
a-001 ,1.2
A-002,-999
A-003,<LOD
A-004,0
```

## 2. 调用（Agent 按 SKILL.md 执行的顺序）

1. 读 `/input/case.json` 与 `task.md`，认领数据文件、字典、QC 规则、工单、输出契约。
2. 建 `/app/work/raw/` 快照并记录哈希；探测编码与分隔符。
3. 读字典把 `conc_mgL` 映射为「浓度 (mg/L)」，读 QC 规则得上下限与单位因子。
4. 分类缺失：`-999` → 录入缺失；`<LOD` → 低于检出限（不填补）；`0` → 真值 0。
5. 去重：`A-001` 与 `a-001 ` 归一化后为近似重复，按"信息更完整"保留一条。
6. 单位换算：仅当 QC 规则给出因子时换算，并记录映射。
7. 生成质量报告并做一致性自检，写 `/app/output/result.json`（含全部 output_contract 字段 + case_id）。

## 3. 示意输出（result.json 节选，标注为示例）

```json
{
  "case_id": "case-demo-000",
  "status": "success",
  "cleaned_table": "cleaned_data.csv",
  "quality_report": {
    "per_field": {
      "conc_mgL": {
        "missing_rate": 0.2,
        "missing_type_counts": {"entry_missing": 1, "below_lod": 1, "true_zero": 1}
      }
    },
    "consistency_check": {"status": "pass", "discrepancies": []}
  },
  "change_records": [
    {"action": "dedup", "group": "a-001", "members": [0, 1], "kept": 0, "basis": "most_complete"}
  ],
  "uncertainty": ["单位因子未在 QC 规则中给出，故未做换算（示例）"]
}
```

## 4. 运行参考脚本（可选）

```bash
cd /app && python scripts/clean.py --rules rules.yaml --out /app/output
```

规则文件由 `templates/rules.yaml` 复制并按字典/QC 规则/工单填写后使用。
