# research-data-cleaning

科研数据清洗与处理 Skill（Playground challenge `challenge-a0e888fa`）。

一个可被 Agent 调用的「科研数据清洗与处理」标准作业程序：按数据字典与逐指标 QC 规则，对科研/汇总表格数据完成缺失值分类（不填补）、异常值标记、重复记录识别、单位/编码转换与数据质量报告，并保留可复核、可复跑的证据链。

## 目录

- `SKILL.md` —— Skill 主程序（用途、硬性纪律、0–7 阶段作业流程、输出契约、异常处理、自检清单）。
- `templates/rules.yaml` —— 清洗规则配置模板（缺失码、字段规则、单位因子、上下限、去重规则）。
- `templates/data-dictionary.md` / `templates/quality-report-template.md` —— 数据字典与质量报告模板。
- `scripts/clean.py` —— pandas 参考实现（编码探测 → 缺值分类 → 异常标记 → 单位换算 → 去重 → 报告 + 一致性自检）。
- `examples/minimal-example.md` —— 最小调用示例（示意）。
- `SUBMISSION.md` —— 好任务 / 好作品 / 好效果说明。

## 两条硬约束

- 绝不填补缺失/无效值。
- 绝不推断总体统计。

详见 `SKILL.md`。
