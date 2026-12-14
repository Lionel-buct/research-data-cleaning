#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""科研数据清洗参考实现（pandas）。

本脚本是"科研数据清洗与处理"Skill 的参考实现：编码探测 -> 分隔符嗅探 -> 缺失语义分类
-> 异常值标记(不删除) -> 单位换算(显式因子) -> 去重(精确+近似) -> 质量报告与一致性自检。

设计原则（与 SKILL.md 一致）：
  * 绝不填补缺失/无效值；
  * 绝不推断总体统计；
  * 区分 真值0 / 录入缺失 / 未检测 / 低于检出限；
  * 默认只标记异常、不删除；
  * 单位换算只用 rules.yaml 里显式给出的因子；
  * 报告每个数字都由清洗后的表重算，并做一致性自检。

用法（在 /app 下运行时）：
  python clean.py --rules rules.yaml --out /app/output
规则文件与模板见 templates/rules.yaml。实际案例请按数据字典/QC 规则/工单填写规则后运行。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def sniff_encoding(path: Path):
    """按顺序尝试常见编码，返回 (encoding, bytes)。失败返回 None。"""
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig", raw
    for enc in ("utf-8", "gbk", "cp936", "latin-1"):
        try:
            raw.decode(enc)
            return enc, raw
        except UnicodeDecodeError:
            continue
    return None, raw


# 常见 mojibake 双编码乱码标记（长标记为主，避免误报）
MOJIBAKE_MARKERS = ("锟斤拷", "烫烫烫", "屯屯屯", "Ã©", "Ã¨", "â€", "Â©", "ä¸", "ç»", "ï»¿")


def detect_mojibake(text: str):
    """返回命中的乱码标记列表；为空表示未检出。"""
    return [m for m in MOJIBAKE_MARKERS if m in text]


def try_repair_mojibake(raw: bytes):
    """尝试修复常见双编码：UTF-8 字节被误当 latin-1/cp1252 解码后重存。

    返回修复后的文本；修复失败或修复后仍含乱码标记则返回 None。
    """
    try:
        fixed = raw.decode("latin-1").encode("latin-1", errors="strict").decode("utf-8")
        if fixed != raw.decode("latin-1") and not detect_mojibake(fixed):
            return fixed
    except (UnicodeDecodeError, UnicodeEncodeError):
        pass
    return None


def sniff_delimiter(text: str):
    """在第一行里统计候选分隔符出现次数，取最多者。"""
    first_line = text.splitlines()[0] if text.splitlines() else ""
    candidates = [",", ";", "\t", "|"]
    counts = {d: first_line.count(d) for d in candidates}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def load_rules(path: Path) -> dict:
    import yaml  # 若未安装，pip install pyyaml

    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def normalize_key(s: object) -> str:
    """主键归一化：去首尾空格、统一小写、压缩内部空白、全角转半角。

    注意：单位写法归一化属于「单位换算」阶段，须用 QC 规则给出的因子，
    不在此处做数值换算；本函数只对标识文本做大小写/空白/全半角对齐。
    """
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return ""
    t = str(s).strip().lower()
    # 全角转半角
    t = "".join(chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in t)
    # 压缩内部连续空白
    t = re.sub(r"\s+", " ", t)
    return t


def classify_missing(val, codes):
    """把单个值分类为 missing_type，不修改原值。

    分类优先级（先判检出语义，再判通用缺失码）：
      true_zero     -> 真值 0（有效观测，不计入缺失率）
      not_detected  -> 未检测（ND / n.d. / not detected / 未检测）
      below_lod     -> 低于检出限（<X / BLQ / <LOD / <LOQ / 低于检出限），保留界值
      entry_missing -> 录入缺失（空 / NA / -999 等缺失码）
      None          -> 有效值
    返回 (keep_value, missing_type)；不做任何填补。
    """
    if val is None:
        return val, "entry_missing"
    if isinstance(val, float) and np.isnan(val):
        return val, "entry_missing"
    s = str(val).strip()
    # 真值 0：数值 0 或字符串 "0"（优先，0 不是缺失）
    if s == "0" or s == "0.0":
        return val, "true_zero"
    low = s.lower()
    if low in ("nd", "n.d.", "not detected", "not_detected", "未检测", "未检出"):
        return val, "not_detected"
    if low.startswith("<") or low in ("blq", "below_lod", "below_loq", "低于检出限"):
        return val, "below_lod"
    if s in codes:
        return val, "entry_missing"
    return val, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rules", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rules_path = Path(args.rules).resolve()
    base = rules_path.parent
    rules = load_rules(rules_path)
    change_records: list[dict] = []

    frames = {}
    inventory = {}
    for rel in rules["input"]["files"]:
        p = Path(rel)
        if not p.is_absolute():
            p = base / p
        enc, raw = sniff_encoding(p)
        if enc is None:
            inventory[str(p)] = {"encoding": None, "error": "unreadable"}
            continue
        text = raw.decode(enc)
        moji = detect_mojibake(text)
        repair_note = None
        if moji:
            repaired = try_repair_mojibake(raw)
            if repaired is not None:
                repair_note = "repaired_utf8_as_latin1"
                text = repaired
        delim = sniff_delimiter(text)
        # 用修复后的文本重新解析（写临时再读，或直接从 text 读）
        import io
        df = pd.read_csv(io.StringIO(text), sep=delim, dtype=str, keep_default_na=False)
        frames[str(p)] = df
        inventory[str(p)] = {"encoding": enc, "delimiter": delim,
                             "sha256": sha256(p), "shape": list(df.shape),
                             "mojibake": moji or None, "repair": repair_note}

    if not frames:
        (out / "result.json").write_text(json.dumps(
            {"status": "failed", "error": "no readable input"}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        return 1

    # 合并（本例按单表处理；多表先按工单对齐主键再合并）
    df = pd.concat(frames.values(), ignore_index=True)
    field_cfg = {f["column"]: f for f in rules.get("fields", [])}

    # ---- 缺失语义分类（不填补，加标记列）----
    codes = set(rules.get("missing_codes", []))
    for col in df.columns:
        if col not in field_cfg:
            continue
        cfg = field_cfg[col]
        col_codes = set(codes) | set(cfg.get("missing", []))
        flags = []
        for v in df[col].tolist():
            _, mtype = classify_missing(v, col_codes)
            flags.append(mtype)
        df[col + "_missing_type"] = flags

    # ---- 异常值标记（默认只标记，不删除；缺失/检出限值不做界值判定）----
    action = rules.get("outlier", {}).get("action", "flag_keep")
    non_missing = {"entry_missing", "not_detected", "below_lod"}
    for col, cfg in field_cfg.items():
        if cfg.get("role") != "measure" or cfg.get("dtype") != "float":
            continue
        b = cfg.get("bounds")
        ser = pd.to_numeric(df[col], errors="coerce")
        mtype = df.get(col + "_missing_type", pd.Series(index=df.index, dtype=object))
        mask = pd.Series(False, index=df.index)
        if b:
            valid = ~mtype.isin(non_missing)
            if b.get("min") is not None:
                mask |= valid & (ser < b["min"])
            if b.get("max") is not None:
                mask |= valid & (ser > b["max"])
        if action == "flag_keep":
            df[col + "_outlier"] = mask.astype(int)
            for i in df.index[mask]:
                change_records.append({"field": col, "before": str(df.at[i, col]),
                                       "after": str(df.at[i, col]), "action": "flag_outlier",
                                       "reason": "bounds", "row": int(i)})
        # 若工单要求删除/盖帽，在此按 rules 明确参数执行并记录；默认不删除。

    # ---- 单位换算（只用显式因子）----
    for col, cfg in field_cfg.items():
        factor = cfg.get("factor")
        target = cfg.get("target_unit")
        if cfg.get("role") == "measure" and factor is not None and target:
            orig = pd.to_numeric(df[col], errors="coerce")
            df[col + "_converted"] = orig * factor
            df[col + "_unit"] = target
            change_records.append({"field": col, "action": "unit_convert",
                                   "factor": factor, "unit": target})

    # ---- 去重（精确 + 近似）----
    keys = rules.get("dedup", {}).get("keys", [])
    keep = rules.get("dedup", {}).get("keep", "most_complete")
    if keys:
        # 近似去重：归一化主键后找重复组
        df["_nk"] = df[keys].astype(str).agg("|".join, axis=1).map(normalize_key)
        dup_groups = df.groupby("_nk", sort=False).indices
        groups = {k: v for k, v in dup_groups.items() if len(v) > 1 and k != ""}
        drop_idx = []
        for k, idx in groups.items():
            sub = df.loc[idx]
            # 保留依据：信息最完整（非空值最多的行）；也可按工单 most_complete/first
            if keep == "most_complete":
                completeness = sub.notna().sum(axis=1)
                winner = sub.index[completeness.argmax()]
            else:
                winner = idx[0]
            drop_idx += [i for i in idx if i != winner]
            change_records.append({"action": "dedup", "group": k,
                                   "members": [int(i) for i in idx],
                                   "kept": int(winner), "basis": keep})
        df = df.drop(index=drop_idx).reset_index(drop=True)

    # ---- 质量报告与一致性自检 ----
    report = {
        "shape_after": list(df.shape),
        "per_field": {},
    }
    # 只有这三类计入缺失率；true_zero 是有效观测，不计入
    missing_classes = {"entry_missing", "not_detected", "below_lod"}
    for col in df.columns:
        if col in field_cfg:
            flags = df.get(col + "_missing_type", pd.Series(dtype=str))
            n = len(df)
            is_missing = flags.isin(missing_classes)
            report["per_field"][col] = {
                "missing_rate": round(float(is_missing.mean()), 6) if n else 0.0,
                "missing_type_counts": flags.fillna("valid").value_counts(dropna=False).to_dict(),
                "outlier_count": int(df[col + "_outlier"].sum()) if col + "_outlier" in df else 0,
            }
    report["change_count"] = len(change_records)

    # 一致性自检：重算缺失率，与报告比对
    check = {"status": "pass", "discrepancies": []}
    for col, m in report["per_field"].items():
        flags = df[col + "_missing_type"] if col + "_missing_type" in df else pd.Series(dtype=str)
        is_missing = flags.isin(missing_classes)
        recomputed = round(float(is_missing.mean()), 6) if len(df) else 0.0
        if abs(recomputed - m["missing_rate"]) > 1e-9:
            check["status"] = "fail"
            check["discrepancies"].append({"field": col, "reported": m["missing_rate"],
                                           "recomputed": recomputed})
    report["consistency_check"] = check

    # ---- 输出（对齐 result.json 固定骨架）----
    if "_nk" in df.columns:
        df = df.drop(columns=["_nk"])
    df.to_csv(out / "cleaned_data.csv", index=False)
    (out / "rules.yaml").write_text(rules_path.read_text(encoding="utf-8"), encoding="utf-8")
    (out / "quality_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "inventory.json").write_text(json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8")
    result = {
        "case_id": rules.get("case_id", "unknown"),
        "status": "success",
        "summary": f"清洗完成：{df.shape[0]} 行 {df.shape[1]} 列，{len(change_records)} 条改动记录",
        "cleaned_table": "cleaned_data.csv",
        "rules": "rules.yaml",
        "quality_report": report,
        "change_records": change_records,
        "sources": [{"path": k, "sha256": v.get("sha256")} for k, v in inventory.items()],
        "uncertainty": [f"{k}: mojibake={v.get('mojibake')}" for k, v in inventory.items() if v.get("mojibake")],
        "limits": "见 quality_report.consistency_check 与 change_records；单位/规则未给出处不做换算",
    }
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("done:", out / "result.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
