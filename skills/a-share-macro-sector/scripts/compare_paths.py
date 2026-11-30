#!/usr/bin/env python3
"""Compare aligned CNY unit-value histories on the dates supplied by the user."""

import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path


def fields(value, keys, where):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f"{where} 的字段必须为 {', '.join(sorted(keys))}")


def no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复的 JSON 字段 {key}")
        result[key] = value
    return result


def parse_date(value):
    if not isinstance(value, str):
        raise ValueError("日期必须为 YYYY-MM-DD")
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("日期必须为 YYYY-MM-DD")
    return day


def path_metrics(values, days):
    high = values[0]
    high_at = 0
    depth = 0.0
    peak = trough = None
    for i, value in enumerate(values):
        if value >= high:
            high, high_at = value, i
        else:
            loss = 1.0 - value / high
            if loss > depth:
                depth, peak, trough = loss, high_at, i
    recovery = None
    if trough is not None:
        recovery = next((i for i in range(trough + 1, len(values))
                         if values[i] >= values[peak]), None)
    span = (days[-1] - days[0]).days
    growth = values[-1] / values[0]
    if not math.isfinite(growth) or growth <= 0:
        raise ValueError("净值变化超出可表示范围")
    return {
        "total_return_pct": (growth - 1) * 100,
        "cagr_pct": (growth ** (365.2425 / span) - 1) * 100 if span >= 365 else None,
        "max_drawdown_loss_pct": depth * 100,
        "current_drawdown_loss_pct": (1.0 - values[-1] / high) * 100,
        "days_since_high": (days[-1] - days[high_at]).days,
        "peak_at": days[peak].isoformat() if peak is not None else None,
        "trough_at": days[trough].isoformat() if trough is not None else None,
        "regained_peak_at": days[recovery].isoformat() if recovery is not None else None,
    }


def compare(data):
    keys = {"currency", "benchmark", "series", "observations"}
    if isinstance(data, dict) and "design" in data:
        keys.add("design")
    fields(data, keys, "输入")
    if data["currency"] != "CNY":
        raise ValueError("请先将全部曲线统一为人民币总回报口径")
    series = data["series"]
    if not isinstance(series, dict) or len(series) < 2:
        raise ValueError("需要至少两条曲线")
    for name, basis in series.items():
        if not name.strip() or basis not in ("net_unit_value", "total_return_index"):
            raise ValueError("请指明曲线名和 net_unit_value 或 total_return_index 口径")
    benchmark = data["benchmark"]
    if not isinstance(benchmark, str) or benchmark not in series:
        raise ValueError("比较基准须在曲线中")
    rows = data["observations"]
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("至少需要两个共同观测日期")
    days = []
    histories = {name: [] for name in series}
    for row in rows:
        fields(row, ("date", "values"), "观测")
        day = parse_date(row["date"])
        if days and day <= days[-1]:
            raise ValueError("观测日期应严格递增")
        days.append(day)
        fields(row["values"], series, str(day))
        for name, value in row["values"].items():
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{day} 的 {name} 需要有限且大于零的单位净值或指数点位")
            histories[name].append(value)
    results = {name: {"basis": series[name], **path_metrics(values, days)}
               for name, values in histories.items()}
    for result in results.values():
        result["excess_vs_benchmark_pp"] = (
            result["total_return_pct"] - results[benchmark]["total_return_pct"])
    report = {"start": str(days[0]), "end": str(days[-1]), "observations": len(days),
              "benchmark": benchmark, "currency": data["currency"], "series": results}
    if "design" in data:
        design = data["design"]
        fields(design, ("dynamic_sector", "dynamic_broad", "fixed_sector", "fixed_broad"), "design")
        if any(not isinstance(name, str) or name not in series for name in design.values()):
            raise ValueError("design 引用了未提供的曲线")
        if len(set(design.values())) != 4 or any(series[name] != "net_unit_value"
                                                   for name in design.values()):
            raise ValueError("四组对照需要四条分别构造、成本口径一致的净值曲线")
        gains = {role: results[name]["total_return_pct"] for role, name in design.items()}
        ds, db = gains["dynamic_sector"], gains["dynamic_broad"]
        fs, fb = gains["fixed_sector"], gains["fixed_broad"]
        report["design_contrasts_pp"] = {
            "sector_at_dynamic_weight": ds - db, "timing_in_sector_basket": ds - fs,
            "sector_at_fixed_weight": fs - fb, "timing_in_broad_basket": db - fb,
            "interaction": ds - db - fs + fb, "combined_vs_fixed_broad": ds - fb,
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="含共同日期和总回报曲线的 JSON 文件")
    args = parser.parse_args()
    try:
        data = json.loads(args.input.read_text(encoding="utf-8"), object_pairs_hook=no_duplicate_keys)
        print(json.dumps(compare(data), ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, OSError, OverflowError) as exc:
        parser.exit(2, f"输入或计算错误：{exc}\n")


if __name__ == "__main__":
    main()
