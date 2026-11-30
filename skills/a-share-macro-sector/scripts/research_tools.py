#!/usr/bin/env python3
"""核对A股研究时点、单只ETF持仓及多ETF组合的共同敞口。仅使用标准库。"""

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from itertools import combinations
from pathlib import Path


class InputError(ValueError):
    """输入不能按指定口径可靠计算。"""


def object_without_duplicates(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise InputError(f"JSON 字段重复：{key}")
        obj[key] = value
    return obj


def invalid_constant(value):
    raise InputError(f"JSON 中不能使用 {value}")


def fields(obj, required, optional, where):
    if not isinstance(obj, dict):
        raise InputError(f"{where} 应为 JSON 对象")
    missing = sorted(set(required) - obj.keys())
    unknown = sorted(obj.keys() - set(required) - set(optional))
    if missing or unknown:
        raise InputError(f"{where} 缺少字段 {missing}；无法识别的字段 {unknown}")


def text_field(obj, key, where):
    value = obj[key]
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise InputError(f"{where}.{key} 应为非空、两端无空白的文本")
    return value


def day(obj, key, where):
    value = text_field(obj, key, where)
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise InputError(f"{where}.{key} 使用 YYYY-MM-DD 日期")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise InputError(f"{where}.{key} 日期无效") from exc
    return value  # 已验证定长 ISO 日期，可以按字符串比较。


BEIJING = timezone(timedelta(hours=8))
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?"
    r"(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))"
)


def moment(obj, key, local_day, where):
    if key not in obj:
        return None
    stamp = text_field(obj, key, where)
    if not TIMESTAMP.fullmatch(stamp) or stamp.endswith("-00:00"):
        raise InputError(f"{where}.{key} 须提供 ISO 时间戳并指明已知 UTC 偏移或 Z")
    try:
        instant = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(BEIJING)
    except (ValueError, OverflowError) as exc:
        raise InputError(f"{where}.{key} 时刻无效") from exc
    if instant.date().isoformat() != local_day:
        raise InputError(f"{where}.{key} 换算为北京时间后的日期与对应日期字段不符")
    return instant


def public_state(released_day, released_at, cutoff, cutoff_at):
    if released_day > cutoff:
        return "not_yet_public"
    if released_day < cutoff or cutoff_at is None:
        return "available"
    if released_at is None:
        return "publication_time_unknown"
    return "available" if released_at <= cutoff_at else "not_yet_public"


def rows(obj, key):
    if not isinstance(obj[key], list):
        raise InputError(f"{key} 应为数组")
    return obj[key]


def unique(value, seen, label):
    if value in seen:
        raise InputError(f"{label} 重复：{value}")
    seen.add(value)


def security_key(raw):
    """用明确的交易所和代码归并同一证券的写法，保留其他标识的原有规则。"""
    key = raw.casefold()
    prefix = re.fullmatch(r"(sh|sz|bj)\.?([0-9]{6})", key)
    if prefix:
        market, code = prefix.groups()
        return f"{code}.{market}"
    suffix = re.fullmatch(r"([0-9]{6})(sh|sz|bj)", key)
    if suffix:
        code, market = suffix.groups()
        return f"{code}.{market}"
    return key


def evidence(data):
    fields(data, ("as_of", "items"), ("as_of_at",), "input")
    cutoff = day(data, "as_of", "input")
    cutoff_at = moment(data, "as_of_at", cutoff, "input")
    seen_ids, versions_by_day = set(), {}
    latest, future, superseded, unknown = {}, [], [], []
    for i, item in enumerate(rows(data, "items")):
        where = f"items[{i}]"
        fields(item, ("id", "series", "kind", "reference_on", "published_on", "source", "value"),
               ("effective_on", "published_at"), where)
        key = text_field(item, "id", where)
        unique(key, seen_ids, "证据 id")
        kind = text_field(item, "kind", where)
        if kind not in ("observation", "announcement", "forecast"):
            raise InputError(f"{where}.kind 应为 observation、announcement 或 forecast")
        reference = day(item, "reference_on", where)
        published = day(item, "published_on", where)
        published_at = moment(item, "published_at", published, where)
        if kind != "forecast" and reference > published:
            raise InputError(f"{where} 观测期或决定日期晚于披露日；预测使用 forecast")
        if "effective_on" in item:
            if kind != "announcement":
                raise InputError(f"{where}.effective_on 仅用于公告")
            day(item, "effective_on", where)
        series = text_field(item, "series", where)
        text_field(item, "source", where)
        text_field(item, "value", where)
        group = (series, kind, reference)
        state = public_state(published, published_at, cutoff, cutoff_at)
        if state == "publication_time_unknown":
            unknown.append(key)
            continue
        if state == "not_yet_public":
            future.append(key)
            continue
        versions = versions_by_day.setdefault((group, published), set())
        if published_at in versions or (versions and (published_at is None or None in versions)):
            raise InputError(f"{where} 同组同日版本无法确定先后，请核对首次公开的具体时刻")
        versions.add(published_at)
        rank = (published, published_at)
        previous = latest.get(group)
        if previous is not None and previous[0] > rank:
            superseded.append(key)
            continue
        if previous is not None:
            superseded.append(previous[1]["id"])
        latest[group] = (rank, item)

    eligible = []
    for group in sorted(latest):
        item = latest[group][1].copy()
        if "effective_on" in item:
            item["effective_date_relation"] = (
                "after_as_of" if item["effective_on"] > cutoff else "on_or_before_as_of")
        eligible.append(item)
    result = {"as_of": cutoff, "eligible": eligible,
              "superseded_ids": sorted(superseded), "not_yet_public_ids": sorted(future)}
    if cutoff_at is not None:
        result.update(as_of_at=data["as_of_at"], time_unknown_ids=sorted(unknown))
    return result


BUCKETS = ("direct", "headwind", "indirect", "mixed", "other", "unknown", "cash")
# 1 个整数单位 = 基金净资产的 0.0001 个百分点。
SCALE = 10_000


def weight_units(value, where, *, allow_zero=False):
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise InputError(f"{where}.weight_pct 应用 JSON 数字填写百分数")
    value = Decimal(value)
    if not value.is_finite() or value < 0 or value > 100 or (value == 0 and not allow_zero):
        bounds = "在 0 到 100 之间" if allow_zero else "大于 0 且不超过 100"
        raise InputError(f"{where} 的百分数必须{bounds}")
    # 先检查小数位，再将可表示的权重换算成整数。
    if value.as_tuple().exponent < -4:
        raise InputError(f"{where}.weight_pct 最多四位小数，单位为百分点")
    return int(value * SCALE)


def exposure(data, *, target_holdings_on=None):
    metadata = ("fund", "thesis", "source", "denominator", "as_of", "holdings_on", "published_on")
    fields(data, (*metadata, "positions"), ("as_of_at", "published_at"), "input")
    cutoff = day(data, "as_of", "input")
    cutoff_at = moment(data, "as_of_at", cutoff, "input")
    snapshot = day(data, "holdings_on", "input")
    publication = day(data, "published_on", "input")
    publication_at = moment(data, "published_at", publication, "input")
    for key in ("fund", "thesis", "source", "denominator"):
        text_field(data, key, "input")
    if data["denominator"] != "fund_nav":
        raise InputError("denominator 须为 fund_nav（占基金净资产）")
    if snapshot > publication:
        raise InputError("持仓日不能晚于该持仓快照的公开日")
    audit = {key: data[key] for key in metadata if key != "source"}
    audit.update({k: data[k] for k in ("as_of_at", "published_at") if k in data})
    report_state = public_state(publication, publication_at, cutoff, cutoff_at)
    if report_state != "available":
        return {**audit, "status": report_state}
    if target_holdings_on is not None and snapshot != target_holdings_on:
        return {**audit, "status": "different_holdings_date", "source": data["source"]}

    bucket_units = dict.fromkeys(BUCKETS, 0)
    seen, late_basis, unknown_basis, allocations = set(), [], [], []
    for i, row in enumerate(rows(data, "positions")):
        where = f"positions[{i}]"
        fields(row, ("id", "weight_pct", "bucket", "basis"), ("basis_known_on", "basis_known_at"), where)
        position = text_field(row, "id", where)
        unique(security_key(position), seen, "同一持仓快照的证券标识")
        bucket = text_field(row, "bucket", where)
        if bucket not in BUCKETS:
            raise InputError(f"{where}.bucket 应为 {', '.join(BUCKETS)} 之一")
        text_field(row, "basis", where)
        if (bucket != "unknown" or "basis_known_at" in row) and "basis_known_on" not in row:
            raise InputError(f"{where} 已归类持仓需提供 basis_known_on")
        classification = {"basis": row["basis"]}
        if "basis_known_on" in row:
            basis_on = day(row, "basis_known_on", where)
            basis_at = moment(row, "basis_known_at", basis_on, where)
            basis_state = public_state(basis_on, basis_at, cutoff, cutoff_at)
            if basis_state == "available":
                classification["basis_known_on"] = basis_on
                if basis_at is not None:
                    classification["basis_known_at"] = row["basis_known_at"]
            else:
                bucket = "unknown"
                if basis_state == "publication_time_unknown":
                    unknown_basis.append(position)
                    classification = {"basis": "无法确认归类依据在截止时点前已公开"}
                else:
                    late_basis.append(position)
                    classification = {"basis": "截至研究日，归类依据尚不可用"}
        elif cutoff_at is not None:
            unknown_basis.append(position)
            classification = {"basis": "分类未知，缺少带日期的公开依据"}
        units = weight_units(row["weight_pct"], where)
        bucket_units[bucket] += units
        allocations.append({"id": position, "weight_pct": units / SCALE,
                            "bucket": bucket, **classification})
    covered = sum(bucket_units.values())
    remaining = 100 * SCALE - covered
    if remaining < 0:
        raise InputError("持仓权重合计超过净资产 100%，请核对口径、币种、重复或杠杆")
    if cutoff_at is not None:
        audit["basis_time_unknown_ids"] = sorted(unknown_basis)
    unresolved = remaining + bucket_units["mixed"] + bucket_units["unknown"]
    return {**audit, "status": "available", "source": data["source"],
            "disclosed_input_pct": covered / SCALE, "unreported_to_input_pct": remaining / SCALE,
            "bucket_pct": {k: v / SCALE for k, v in bucket_units.items()},
            "unresolved_direction_pct": unresolved / SCALE,
            "late_basis_ids": sorted(late_basis), "positions": allocations}


def portfolio(data):
    """按账户权重穿透同一持仓日的已公开多头基金快照。"""
    required = ("as_of", "weights_on", "holdings_on", "thesis", "cash_pct", "other_pct", "funds")
    fields(data, required, ("as_of_at", "weights_at"), "input")
    cutoff = day(data, "as_of", "input")
    cutoff_at = moment(data, "as_of_at", cutoff, "input")
    weights_on = day(data, "weights_on", "input")
    weights_at = moment(data, "weights_at", weights_on, "input")
    if public_state(weights_on, weights_at, cutoff, cutoff_at) != "available":
        raise InputError("账户权重在截止时点尚不可用或时刻未确认")
    snapshot = day(data, "holdings_on", "input")
    if snapshot > cutoff:
        raise InputError("组合核验的持仓日不得晚于研究日")
    thesis = text_field(data, "thesis", "input")
    cash = Decimal(weight_units(data["cash_pct"], "cash_pct", allow_zero=True)) / SCALE
    other = Decimal(weight_units(data["other_pct"], "other_pct", allow_zero=True)) / SCALE
    total = cash + other
    buckets = dict.fromkeys(BUCKETS, Decimal(0))
    buckets.update(cash=cash, outside_unclassified=other, unreported_in_funds=Decimal(0),
                   unavailable_funds=Decimal(0))
    summaries = []
    securities = {}
    holdings = {}
    seen_funds = set()
    for i, fund in enumerate(rows(data, "funds")):
        where = f"funds[{i}]"
        fields(fund, ("fund", "weight_pct", "report"), (), where)
        name = text_field(fund, "fund", where)
        unique(security_key(name), seen_funds, "组合基金")
        weight = Decimal(weight_units(fund["weight_pct"], where)) / SCALE
        total += weight
        summary = {"fund": name, "account_weight_pct": float(weight), "status": "no_report"}
        summaries.append(summary)
        report = fund["report"]
        if report is not None:
            fields(report, ("source", "denominator", "holdings_on", "published_on", "positions"),
                   ("published_at",), f"{where}.report")
            audit = exposure({**report, "as_of": cutoff, "fund": name, "thesis": thesis,
                              **({"as_of_at": data["as_of_at"]} if cutoff_at else {})},
                             target_holdings_on=snapshot)
            summary["status"] = audit["status"]
            if audit["status"] in ("available", "different_holdings_date"):
                summary.update(holdings_on=audit["holdings_on"], published_on=audit["published_on"],
                               source=audit["source"])
        if summary["status"] != "available":
            buckets["unavailable_funds"] += weight
            continue

        summary["input_coverage_pct_of_fund"] = audit["disclosed_input_pct"]
        for key in ("late_basis_ids", "basis_time_unknown_ids"):
            if audit.get(key):
                summary[key] = audit[key]
        unreported = Decimal(str(audit["unreported_to_input_pct"]))
        buckets["unreported_in_funds"] += weight * unreported / 100
        holdings[name] = {}
        for row in audit["positions"]:
            key = security_key(row["id"])
            part = Decimal(str(row["weight_pct"]))
            account_part = weight * part / 100
            bucket = row["bucket"]
            if key == "cash":
                if bucket not in ("cash", "unknown"):
                    raise InputError(f"{where} 的 CASH 与证券分类矛盾")
                buckets[bucket] += account_part
                continue
            if bucket == "cash":
                raise InputError(f"{where} 组合核验的基金现金须使用保留标识 CASH")
            holdings[name][key] = part
            securities.setdefault(key, []).append((name, part, account_part, bucket))
    if total != 100:
        raise InputError("基金仓位、账户现金和其他未分类资产权重之和必须为 100%")

    security_rows = []
    conflicts = []
    for key, parts in sorted(securities.items()):
        known = {bucket for _, _, _, bucket in parts if bucket != "unknown"}
        conflict = len(known) > 1
        if conflict:
            conflicts.append(key)
        breakdown = []
        combined = Decimal(0)
        for name, part, account_part, bucket in parts:
            buckets["unknown" if conflict else bucket] += account_part
            combined += account_part
            breakdown.append({"fund": name, "fund_nav_weight_pct": float(part),
                              "account_weight_pct": float(account_part), "reported_bucket": bucket})
        security_rows.append({"id": key, "known_account_weight_pct": float(combined),
                              "funds": breakdown})

    pairs = []
    for a, b in combinations((s["fund"] for s in summaries), 2):
        pair = {"funds": [a, b], "known_security_overlap_lower_bound_pct": None}
        if a in holdings and b in holdings:
            common = sorted(holdings[a].keys() & holdings[b].keys())
            overlap = sum(min(holdings[a][k], holdings[b][k]) for k in common)
            pair.update(known_security_overlap_lower_bound_pct=float(overlap), security_ids=common)
        pairs.append(pair)
    unresolved = sum(buckets[key] for key in ("mixed", "unknown", "outside_unclassified",
                                              "unreported_in_funds", "unavailable_funds"))
    return {**{k: data[k] for k in ("as_of", "as_of_at", "weights_on", "weights_at",
                                     "holdings_on", "thesis") if k in data},
            "denominator": "account_nav", "funds": summaries, "pairs": pairs,
            "securities": security_rows, "conflicting_security_ids": conflicts,
            "account_bucket_pct": {k: float(v) for k, v in buckets.items()},
            "account_cash_pct": float(cash), "known_fund_cash_pct": float(buckets["cash"] - cash),
            "unresolved_direction_pct": float(unresolved)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("evidence", "exposure", "portfolio"))
    parser.add_argument("input", type=Path, help="UTF-8 JSON 文件路径")
    args = parser.parse_args()
    try:
        with args.input.open(encoding="utf-8") as stream:
            data = json.load(stream, parse_float=Decimal, parse_constant=invalid_constant,
                             object_pairs_hook=object_without_duplicates)
        result = {"evidence": evidence, "exposure": exposure, "portfolio": portfolio}[args.operation](data)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, DecimalException, RecursionError) as exc:
        print(f"输入错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
