#!/usr/bin/env python3
"""
전략 검증 9단계 엔진
====================
어떤 매매 규칙이든 같은 순서로 깐깐하게 검증하고, 판정표가 붙은 보고서를 만든다.

  0. 미래 보기 검사      : 규칙이 몰래 미래 데이터를 쓰는지 자동 점검
  1. 데이터 준비        : 날짜 정렬, 주기(일/주/월) 자동 판별, 배당 포함 수익률
  2. 규칙              : 전략 파일의 weights(df, **params) → 매 시점 '정한' 주식 비중
  3. 백테스트          : 한 칸 늦게 적용(미래 정보 금지) + 거래비용
  4. 성적표            : CAGR, 변동성, 샤프, 최대낙폭(MDD), 회복기간
  5. 표본 외 검증       : 앞 절반으로 고른 설정을 뒤 절반(처음 보는 데이터)에 적용
  6. 견고성            : 설정 조합 전부 시험 + 연습·실전 순위 상관(과최적화 신호)
  7. 몬테카를로         : 1년 덩어리로 섞은 '있을 법한 20년' 수천 번
  8. 리스크 점검        : 같은 위험 비교, 한 칸 더 늦게 실행, 거래비용 상승, 기간별·위기별
  9. 오늘의 신호        : 지금 규칙이 말하는 비중

전략 파일 형식 (파이썬):
    PARAMS  = {"n": [6, 8, 10, 12]}          # 미리 정한 설정 후보 (견고성 검사용)
    DEFAULT = {"n": 10}                      # 미리 정한 기본값
    def weights(df, n):                      # df: price, ret 열 (+ 원본 열들), df.attrs["ppy"]
        ...                                  # t 시점까지의 정보만으로 정한 비중 Series 반환
    def benchmark(df): ...                   # (선택) '이것보다 나아야 의미 있다'는 비교 대상

사용법:
    python3 validate.py --data 가격.csv --strategy 전략.py [--split 1950-01-01]
                        [--cost 0.001] [--cash-rate 0.0] [--out 결과폴더] [--name 전략이름]
"""
from __future__ import annotations

import argparse
import importlib.util
import itertools
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

# 미국 주식 기준 대표 위기 구간 (데이터 범위 안에 있는 것만 사용)
CRISES = {
    "대공황 1929-32": ("1929-09-01", "1932-06-30"),
    "오일쇼크 1973-74": ("1973-01-01", "1974-09-30"),
    "블랙먼데이 1987": ("1987-08-01", "1987-12-31"),
    "닷컴붕괴 2000-02": ("2000-09-01", "2002-09-30"),
    "금융위기 2007-09": ("2007-10-01", "2009-02-28"),
    "코로나 2020": ("2020-02-01", "2020-03-31"),
    "2022 금리충격": ("2022-01-01", "2022-09-30"),
}


# ═════════════════════════════════════════════════════════════
# 1. 데이터
# ═════════════════════════════════════════════════════════════
def periods_per_year(idx: pd.DatetimeIndex) -> int:
    d = float(np.median(np.diff(idx.values).astype("timedelta64[D]").astype(float)))
    if d <= 1.5:
        return 252
    if d <= 8:
        return 52
    if d <= 35:
        return 12
    if d <= 100:
        return 4
    return 1


def load_data(path: str) -> tuple[pd.DataFrame, str, bool]:
    raw = pd.read_csv(path)
    dcol = next((c for c in raw.columns if c.strip().lower() in
                 ("date", "datetime", "time", "timestamp", "날짜", "일자")), raw.columns[0])
    raw[dcol] = pd.to_datetime(raw[dcol])
    raw = raw.set_index(dcol).sort_index()
    raw = raw[~raw.index.duplicated(keep="last")]
    cols = {c.strip().lower(): c for c in raw.columns}

    averaged = False
    if "sp500" in cols and "dividend" in cols:  # Robert Shiller 형식: 월평균 가격 + 연배당
        price = raw[cols["sp500"]].astype(float)
        div = raw[cols["dividend"]].astype(float).ffill()
        ret = price.pct_change() + (div.shift(1) / 12) / price.shift(1)
        source = "Shiller S&P 500 월간 데이터 (월평균 가격 + 배당 포함 총수익)"
        averaged = True
    else:
        pc = next((cols[k] for k in ("adj close", "adj_close", "adjclose", "adjusted_close",
                                     "close", "price", "종가") if k in cols), None)
        if pc is None:
            sys.exit("가격 열(Adj Close / Close / price / 종가)을 찾지 못했습니다.")
        price = raw[pc].astype(float)
        ret = price.pct_change()
        source = f"'{pc}' 열" + (" (배당·분할 조정 가격)" if "adj" in pc.lower() else
                                " (조정 가격이 아니면 배당이 빠져 수익률이 낮게 나옴)")

    df = pd.DataFrame({"price": price, "ret": ret})
    for c in raw.columns:
        key = c.strip().lower().replace(" ", "_")
        if key not in df.columns:
            df[key] = raw[c]
    df = df.dropna(subset=["price"])
    df.attrs["ppy"] = periods_per_year(df.index)
    return df, source, averaged


def load_strategy(path: str):
    spec = importlib.util.spec_from_file_location("user_strategy", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "weights"):
        sys.exit("전략 파일에 weights(df, **params) 함수가 없습니다.")
    params = getattr(mod, "PARAMS", {}) or {}
    default = getattr(mod, "DEFAULT", None) or {k: v[len(v) // 2] for k, v in params.items()}
    return mod, params, default


# ═════════════════════════════════════════════════════════════
# 0. 미래 보기 검사
# ═════════════════════════════════════════════════════════════
def lookahead_check(fn, df: pd.DataFrame, params: dict, n_checks: int = 8) -> list:
    """데이터를 중간에서 자른 뒤 계산한 마지막 비중이, 전체로 계산한 같은 날 비중과 같아야 한다."""
    full = fn(df, **params).reindex(df.index)
    bad = []
    for i in np.linspace(len(df) * 0.3, len(df) - 2, n_checks).astype(int):
        part = fn(df.iloc[: i + 1].copy(), **params)
        a, b = full.iloc[i], part.reindex(df.index[: i + 1]).iloc[-1]
        if (pd.isna(a) and pd.isna(b)) or (not pd.isna(a) and not pd.isna(b) and abs(a - b) < 1e-9):
            continue
        bad.append({"날짜": f"{df.index[i]:%Y-%m-%d}", "전체데이터로 계산": None if pd.isna(a) else float(a),
                    "그날까지만으로 계산": None if pd.isna(b) else float(b)})
    return bad


# ═════════════════════════════════════════════════════════════
# 3~4. 백테스트와 성적표
# ═════════════════════════════════════════════════════════════
def backtest(ret, w, cost, cash_rate, ppy, lag=1) -> pd.Series:
    w = w.reindex(ret.index).shift(lag).fillna(0.0)
    turnover = w.diff().abs().fillna(w.abs())
    return w * ret + (1 - w) * cash_rate / ppy - turnover * cost


def drawdown(r: pd.Series) -> pd.Series:
    eq = (1 + r).cumprod()
    return eq / eq.cummax() - 1


def stats(r: pd.Series, ppy: int, w: pd.Series | None = None, lag: int = 1) -> dict:
    r = r.dropna()
    if len(r) < 2:
        return {}
    yrs = len(r) / ppy
    eq = (1 + r).cumprod()
    dd = eq / eq.cummax() - 1
    cagr = eq.iloc[-1] ** (1 / yrs) - 1 if eq.iloc[-1] > 0 else -1.0
    vol = r.std() * math.sqrt(ppy)
    longest = cur = 0
    for v in dd.to_numpy():
        cur = cur + 1 if v < 0 else 0
        longest = max(longest, cur)
    out = {"cagr": cagr, "vol": vol, "sharpe": r.mean() * ppy / vol if vol > 0 else float("nan"),
           "mdd": dd.min(), "calmar": cagr / abs(dd.min()) if dd.min() < 0 else float("nan"),
           "worst": r.min(), "underwater_months": longest * 12 / ppy,
           "start": f"{r.index[0]:%Y-%m}", "end": f"{r.index[-1]:%Y-%m}"}
    if w is not None:
        ww = w.reindex(r.index.union(w.index)).shift(lag).reindex(r.index).fillna(0)
        out["exposure"] = float(ww.mean())
        out["turnover"] = float(ww.diff().abs().sum() / yrs)
    return out


LABELS = [("cagr", "연평균 수익률(CAGR)", "pct"), ("vol", "변동성(연)", "pct"), ("sharpe", "샤프비율", "f2"),
          ("mdd", "최대낙폭(MDD)", "pct"), ("calmar", "칼마비율(CAGR÷MDD)", "f2"), ("worst", "최악의 한 기간", "pct"),
          ("underwater_months", "최장 회복기간(개월)", "f0"), ("exposure", "평균 주식 비중", "pct"),
          ("turnover", "연간 회전율", "pct")]


def fmt(v, kind):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "-"
    return {"pct": f"{v * 100:.1f}%", "f2": f"{v:.2f}", "f0": f"{v:.0f}"}[kind]


def table(rows: dict[str, dict]) -> str:
    names = list(rows)
    s = "| 항목 | " + " | ".join(names) + " |\n|---|" + "---|" * len(names) + "\n"
    s += "| 기간 | " + " | ".join(f"{rows[n].get('start', '')} ~ {rows[n].get('end', '')}" for n in names) + " |\n"
    for key, label, kind in LABELS:
        if not any(key in rows[n] for n in names):
            continue
        s += f"| {label} | " + " | ".join(fmt(rows[n].get(key), kind) for n in names) + " |\n"
    return s


# ═════════════════════════════════════════════════════════════
# 7. 몬테카를로
# ═════════════════════════════════════════════════════════════
def block_bootstrap(r: pd.Series, ppy: int, years: int = 20, n_sims: int = 5000, seed: int = 42):
    rng = np.random.default_rng(seed)
    x = r.dropna().to_numpy()
    block = ppy
    years = max(2, min(years, len(x) // ppy // 2))
    n_blocks = years
    cagrs, mdds = [], []
    chunk = max(50, 2_000_000 // (n_blocks * block))
    done = 0
    while done < n_sims:
        k = min(chunk, n_sims - done)
        starts = rng.integers(0, len(x) - block, size=(k, n_blocks))
        idx = (starts[:, :, None] + np.arange(block)).reshape(k, -1)
        eq = np.cumprod(1 + x[idx], axis=1)
        mdds.append((eq / np.maximum.accumulate(eq, axis=1) - 1).min(axis=1))
        cagrs.append(np.where(eq[:, -1] > 0, eq[:, -1], np.nan) ** (1 / years) - 1)
        done += k
    return np.concatenate(cagrs), np.concatenate(mdds), years


# ═════════════════════════════════════════════════════════════
# 실행
# ═════════════════════════════════════════════════════════════
def main() -> None:
    ap = argparse.ArgumentParser(description="전략 검증 9단계")
    ap.add_argument("--data", required=True)
    ap.add_argument("--strategy", required=True)
    ap.add_argument("--split", default=None, help="표본 외 시작일 (기본: 평가기간의 중간)")
    ap.add_argument("--cost", type=float, default=0.001, help="비중 100%%p 변경당 거래비용 (기본 0.1%%)")
    ap.add_argument("--cash-rate", type=float, default=0.0, help="현금 연이자 (기본 0%%, 보수적)")
    ap.add_argument("--out", default="validation_out")
    ap.add_argument("--name", default=None)
    ap.add_argument("--sims", type=int, default=5000)
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df, source, averaged = load_data(a.data)
    ppy = df.attrs["ppy"]
    mod, PARAMS, DEFAULT = load_strategy(a.strategy)
    name = a.name or Path(a.strategy).stem
    fn = mod.weights
    ret = df["ret"]
    freq = {252: "일봉", 52: "주봉", 12: "월봉", 4: "분기", 1: "연간"}[ppy]
    res: dict = {"strategy": name, "data_source": source, "frequency": freq, "default": DEFAULT,
                 "params": PARAMS, "cost": a.cost, "cash_rate": a.cash_rate}
    bt = lambda w, lag=1, cost=a.cost: backtest(ret, w, cost, a.cash_rate, ppy, lag)  # noqa: E731

    # ── 0. 미래 보기 검사 ──
    leaks = lookahead_check(fn, df, DEFAULT)
    res["lookahead_leaks"] = leaks

    # ── 2. 모든 조합의 비중 계산 ──
    keys = list(PARAMS)
    combos = [dict(zip(keys, v)) for v in itertools.product(*[PARAMS[k] for k in keys])] if keys else [{}]
    if DEFAULT not in combos:
        combos.append(DEFAULT)
    W = {json.dumps(c, sort_keys=True): fn(df, **c).reindex(df.index) for c in combos}
    w_def = W[json.dumps(DEFAULT, sort_keys=True)]
    has_bench = hasattr(mod, "benchmark")
    w_bench = mod.benchmark(df).reindex(df.index) if has_bench else None

    # 공정한 비교: 모든 조합의 준비기간이 끝난 뒤부터 같은 구간으로 평가
    firsts = [w.first_valid_index() for w in W.values() if w.first_valid_index() is not None]
    if has_bench and w_bench.first_valid_index() is not None:
        firsts.append(w_bench.first_valid_index())
    start_pos = max(df.index.get_loc(f) for f in firsts) + 2
    ev = df.index[start_pos:]
    split = pd.Timestamp(a.split) if a.split else ev[len(ev) // 2]
    ins, oos = ev[ev < split], ev[ev >= split]
    if len(ins) < ppy * 3 or len(oos) < ppy * 3:
        sys.exit("연습/실전 구간이 각각 3년 이상이어야 합니다. 데이터를 늘리거나 --split을 조정하세요.")
    res["periods"] = {"평가 시작": f"{ev[0]:%Y-%m-%d}", "표본 외 시작": f"{split:%Y-%m-%d}",
                      "끝": f"{ev[-1]:%Y-%m-%d}"}

    w_bh = pd.Series(1.0, index=df.index)
    r_def, r_bh = bt(w_def), ret.copy()
    r_late = bt(w_def, lag=2)

    # 같은 위험 비교: 사서 보유를 '항상 c배'만 들고 있는 것 (c는 연습 구간에서만 정함)
    c = float(np.clip(r_def.loc[ins].std() / r_bh.loc[ins].std(), 0.05, 3))
    w_eqbh = w_bh * c
    r_eqbh = bt(w_eqbh)
    book = {"사서 보유": (w_bh, r_bh), name: (w_def, r_def),
            f"사서 보유 {c:.0%} (같은 위험)": (w_eqbh, r_eqbh),
            f"{name} (한 칸 늦게)": (w_def, r_late)}
    if has_bench:
        cb = float(np.clip(r_def.loc[ins].std() / bt(w_bench).loc[ins].std(), 0.05, 3))
        book[f"비교전략 {cb:.0%} (같은 위험)"] = (w_bench * cb, bt(w_bench * cb))
        book["비교전략"] = (w_bench, bt(w_bench))
        res["bench_scale"] = cb

    def rows(idx):
        return {k: stats(r.loc[idx], ppy, None if k == "사서 보유" else w,
                         2 if "한 칸 늦게" in k else 1) for k, (w, r) in book.items()}
    res["full"], res["oos"] = rows(ev), rows(oos)
    res["equal_risk_c"] = c

    # ── 5~6. 표본 외 + 견고성 ──
    grid = []
    for k, w in W.items():
        r = bt(w)
        si, so = stats(r.loc[ins], ppy), stats(r.loc[oos], ppy)
        grid.append({**json.loads(k), "sharpe_in": si["sharpe"], "sharpe_oos": so["sharpe"],
                     "mdd_oos": so["mdd"], "cagr_oos": so["cagr"]})
    g = pd.DataFrame(grid)
    g.round(4).to_csv(out / "grid.csv", index=False)
    best = g.loc[g["sharpe_in"].idxmax()]
    best_params = {k: (best[k].item() if hasattr(best[k], "item") else best[k]) for k in keys}
    bh_oos = stats(r_bh.loc[oos], ppy)
    def_oos = res["oos"][name]
    rank_corr = float(g["sharpe_in"].rank().corr(g["sharpe_oos"].rank())) if len(g) >= 5 else float("nan")
    res["robust"] = {
        "조합 수": len(g), "연습 1등 설정": best_params,
        "연습 1등의 실전 순위": int((g["sharpe_oos"] > best["sharpe_oos"]).sum() + 1),
        "연습 1등의 실전 샤프": float(best["sharpe_oos"]),
        "실전 샤프 > 사서보유 비율": float((g["sharpe_oos"] > bh_oos["sharpe"]).mean()),
        "실전 MDD < 사서보유 비율": float((g["mdd_oos"] > bh_oos["mdd"]).mean()),
        "실전 샤프 최소/중앙/최대": [float(g["sharpe_oos"].min()), float(g["sharpe_oos"].median()),
                             float(g["sharpe_oos"].max())],
        "연습-실전 순위상관": rank_corr,
    }

    # ── 8. 리스크 점검: 비용 / 기간별 / 위기 ──
    cost_levels = sorted({0.0, a.cost, a.cost * 5, a.cost * 10})
    res["cost"] = {f"{cl * 100:.2f}%": {"CAGR": stats(bt(w_def, cost=cl).loc[ev], ppy)["cagr"],
                                        "샤프": stats(bt(w_def, cost=cl).loc[ev], ppy)["sharpe"]}
                   for cl in cost_levels}
    chunks = np.array_split(np.arange(len(ev)), 4)
    sub = {}
    for ch in chunks:
        idx = ev[ch]
        label = f"{idx[0]:%Y}~{idx[-1]:%Y}"
        s_s, s_b, s_e = stats(r_def.loc[idx], ppy), stats(r_bh.loc[idx], ppy), stats(r_eqbh.loc[idx], ppy)
        sub[label] = {"전략 샤프": s_s["sharpe"], "사서보유 샤프": s_b["sharpe"],
                      "전략 MDD": s_s["mdd"], "사서보유 MDD": s_b["mdd"],
                      "전략 CAGR": s_s["cagr"], "같은위험 사서보유 CAGR": s_e["cagr"]}
    res["subperiods"] = sub
    crises = {}
    for cname, (s0, s1) in CRISES.items():
        s0, s1 = pd.Timestamp(s0), pd.Timestamp(s1)
        if s0 < ev[0] or s1 > ev[-1]:
            continue
        crises[cname] = {"사서 보유": float((1 + r_bh.loc[s0:s1]).prod() - 1),
                         name: float((1 + r_def.loc[s0:s1]).prod() - 1)}
    res["crises"] = crises

    # ── 7. 몬테카를로 ──
    mc = {}
    for k in ["사서 보유", name, f"사서 보유 {c:.0%} (같은 위험)"]:
        cg, md, yrs = block_bootstrap(book[k][1].loc[ev], ppy, n_sims=a.sims)
        mc[k] = {"cagr": cg, "mdd": md}
    res["mc_years"] = yrs
    res["monte_carlo"] = {k: {"CAGR 중앙값": float(np.nanmedian(v["cagr"])),
                              "CAGR 하위5%": float(np.nanpercentile(v["cagr"], 5)),
                              "MDD 중앙값": float(np.median(v["mdd"])),
                              "MDD 최악5%": float(np.percentile(v["mdd"], 5)),
                              "MDD -30% 이상 확률": float((v["mdd"] <= -0.30).mean()),
                              "MDD -40% 이상 확률": float((v["mdd"] <= -0.40).mean())} for k, v in mc.items()}

    # ── 9. 오늘의 신호 ──
    last = {k: float(w.iloc[-1]) for k, w in W.items() if not pd.isna(w.iloc[-1])}
    res["today"] = {"기준일": f"{df.index[-1]:%Y-%m-%d}", "가격": float(df["price"].iloc[-1]),
                    "기본설정 비중": None if pd.isna(w_def.iloc[-1]) else float(w_def.iloc[-1]),
                    "보유 중인 조합 비율": float(np.mean([v > 0 for v in last.values()])) if last else None,
                    "최근 비중": [{"날짜": f"{d:%Y-%m-%d}", "비중": None if pd.isna(x) else round(float(x), 3)}
                              for d, x in zip(w_def.index[-6:], w_def.iloc[-6:])]}

    # ── 판정 ──
    res["verdict"] = verdict(res, name, c)
    charts(out, df, book, ev, name, g, bh_oos, def_oos, mc, best, w_def)
    write_report(out, res, name, averaged, a)

    def conv(o):
        if isinstance(o, (np.floating, np.integer)):
            return o.item()
        if isinstance(o, np.bool_):
            return bool(o)
        raise TypeError(type(o))
    (out / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=conv))
    print((out / "report.md").read_text().split("## 1.")[0])
    print(f"보고서: {out / 'report.md'}")


def verdict(res, name, c) -> list[dict]:
    V = []

    def add(step, title, status, why):
        V.append({"단계": step, "검사": title, "판정": status, "설명": why})

    full, oos = res["full"], res["oos"]
    s, b, e = oos[name], oos["사서 보유"], oos[f"사서 보유 {c:.0%} (같은 위험)"]
    late = oos[f"{name} (한 칸 늦게)"]
    rb = res["robust"]

    add(0, "미래 보기 없음", "통과" if not res["lookahead_leaks"] else "실패",
        "규칙이 그 시점까지의 정보만 씀" if not res["lookahead_leaks"] else
        f"{len(res['lookahead_leaks'])}곳에서 미래 데이터를 씀. 아래 결과는 전부 무효")
    add(5, "실전에서 위험 대비 수익(샤프)이 사서 보유보다 높음",
        "통과" if s["sharpe"] > b["sharpe"] else "실패", f"{s['sharpe']:.2f} vs {b['sharpe']:.2f}")
    add(5, "실전에서 최대낙폭이 사서 보유보다 작음",
        "통과" if s["mdd"] > b["mdd"] else "실패", f"{s['mdd'] * 100:.1f}% vs {b['mdd'] * 100:.1f}%")
    def same_risk(other):
        """같은 위험으로 맞춘 상대와 비교: 위험 대비 수익(샤프)과 최대낙폭 둘 다 봐야 공정하다.
        (수익률만 보면, 연습 구간에서 맞춘 위험이 실전에서 달라진 효과에 속을 수 있음)"""
        wins = int(s["sharpe"] >= other["sharpe"] - 0.01) + int(s["mdd"] >= other["mdd"] - 0.01)
        why = (f"샤프 {s['sharpe']:.2f} vs {other['sharpe']:.2f}, MDD {s['mdd'] * 100:.1f}% vs "
               f"{other['mdd'] * 100:.1f}%, CAGR {s['cagr'] * 100:.1f}% vs {other['cagr'] * 100:.1f}%")
        return {2: "통과", 1: "주의", 0: "실패"}[wins], why

    add(8, "그냥 '덜 들고 있는 것'보다 나음 (같은 위험 사서 보유, 실전)", *same_risk(e))
    if "비교전략" in oos:
        bs = next(v for k, v in oos.items() if k.startswith("비교전략 ") and "같은 위험" in k)
        st, why = same_risk(bs)
        add(8, "더 단순한 비교전략(같은 위험)보다 나음 (실전)", st,
            why + ("" if st == "통과" else ". 규칙을 복잡하게 만든 보람이 실전에서 확인되지 않음"))
    share = rb["실전 샤프 > 사서보유 비율"]
    add(6, "설정을 바꿔도 통함 (조합 중 사서 보유를 이긴 비율)",
        "통과" if share >= 0.7 else ("주의" if share >= 0.5 else "실패"), f"{rb['조합 수']}개 중 {share:.0%}")
    rc = rb["연습-실전 순위상관"]
    if rb["조합 수"] >= 5 and not math.isnan(rc):
        add(6, "과최적화 신호 없음 (연습 잘한 설정이 실전도 잘함)",
            "통과" if rc >= 0 else "주의",
            f"순위상관 {rc:+.2f}, 연습 1등의 실전 순위 {rb['연습 1등의 실전 순위']}/{rb['조합 수']}"
            + ("" if rc >= 0 else ". 설정 최적화 금지, 미리 정한 기본값 사용"))
    ratio = late["sharpe"] / s["sharpe"] if s["sharpe"] > 0 else float("nan")
    add(8, "한 칸 늦게 실행해도 버팀",
        "통과" if ratio >= 0.8 else ("주의" if ratio >= 0.6 else "실패"),
        f"샤프 {s['sharpe']:.2f} → {late['sharpe']:.2f} ({ratio:.0%} 유지)")
    hi_cost = list(res["cost"].values())[-1]
    add(8, "거래비용이 10배여도 사서 보유보다 샤프 높음 (전체 기간)",
        "통과" if hi_cost["샤프"] > full["사서 보유"]["sharpe"] else "주의",
        f"{list(res['cost'])[-1]} 비용에서 샤프 {hi_cost['샤프']:.2f} vs 사서 보유 {full['사서 보유']['sharpe']:.2f}")
    wins = sum(v["전략 샤프"] > v["사서보유 샤프"] for v in res["subperiods"].values())
    add(8, "4개 시기 중 대부분에서 통함",
        "통과" if wins >= 3 else ("주의" if wins == 2 else "실패"), f"4개 시기 중 {wins}개에서 샤프 우위")
    mc = res["monte_carlo"]
    add(7, "운 나쁜 경우에도 덜 잃음 (몬테카를로 최악 5% 낙폭)",
        "통과" if mc[name]["MDD 최악5%"] > mc["사서 보유"]["MDD 최악5%"] else "주의",
        f"{mc[name]['MDD 최악5%'] * 100:.0f}% vs 사서 보유 {mc['사서 보유']['MDD 최악5%'] * 100:.0f}%")
    if res["lookahead_leaks"]:  # 반칙이 있으면 나머지 판정은 의미가 없다
        for v in V[1:]:
            v["판정"] = "무효"
    return V


def charts(out, df, book, ev, name, g, bh_oos, def_oos, mc, best, w_def) -> None:
    plt.rcParams.update({"figure.dpi": 110, "axes.grid": True, "grid.alpha": 0.3,
                         "axes.spines.top": False, "axes.spines.right": False})
    colors = ["#7f7f7f", "#d62728", "#2ca02c", "#ff9896", "#9467bd", "#1f77b4"]
    en = {"사서 보유": "Buy & Hold", name: f"Strategy ({name})"}
    fig, ax = plt.subplots(3, 1, figsize=(11, 9), sharex=True, gridspec_kw={"height_ratios": [2.2, 1, 0.8]})
    for (k, (w, r)), col in zip(book.items(), colors):
        rr = r.loc[ev]
        lab = en.get(k, k.replace("사서 보유", "Buy & Hold").replace("(같은 위험)", "(same risk)")
                     .replace("(한 칸 늦게)", "(1-bar delay)").replace("비교전략", "Benchmark"))
        ax[0].plot((1 + rr).cumprod(), color=col, lw=1.2, ls="--" if "한 칸" in k else "-", label=lab)
        if k in ("사서 보유", name) or "같은 위험" in k:
            ax[1].plot(drawdown(rr) * 100, color=col, lw=0.9)
    ax[0].set_yscale("log")
    ax[0].legend(fontsize=8, loc="upper left")
    ax[0].set_title("Growth of 1 (log scale)")
    ax[1].set_title("Drawdown (%)")
    wd = w_def.reindex(ev).fillna(0)
    ax[2].fill_between(wd.index, 0, wd * 100, step="post", color="#d62728", alpha=0.35)
    ax[2].set_title("Strategy weight (%)")
    fig.tight_layout()
    fig.savefig(out / "01_equity.png")
    plt.close(fig)

    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    ax[0].scatter(g["sharpe_in"], g["sharpe_oos"], s=16, color="#1f77b4")
    ax[0].scatter([best["sharpe_in"]], [best["sharpe_oos"]], marker="*", s=220, color="red", label="in-sample best")
    ax[0].axhline(bh_oos["sharpe"], color="#7f7f7f", ls="--", label="Buy & Hold (out-of-sample)")
    ax[0].set_xlabel("Sharpe, in-sample (practice)")
    ax[0].set_ylabel("Sharpe, out-of-sample (real test)")
    ax[0].set_title(f"{len(g)} parameter combos")
    ax[0].legend(fontsize=8)
    ax[1].hist(g["sharpe_oos"], bins=min(30, max(5, len(g) // 3)), color="#1f77b4", alpha=0.7)
    ax[1].axvline(bh_oos["sharpe"], color="#7f7f7f", ls="--", label="Buy & Hold")
    ax[1].axvline(def_oos["sharpe"], color="#d62728", label="default setting")
    ax[1].set_title("Out-of-sample Sharpe across combos")
    ax[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "02_robustness.png")
    plt.close(fig)

    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    for (k, v), col in zip(mc.items(), ["#7f7f7f", "#d62728", "#2ca02c"]):
        lab = en.get(k, "Buy & Hold (same risk)")
        ax[0].hist(v["mdd"] * 100, bins=60, alpha=0.4, color=col, label=lab)
        ax[1].hist(v["cagr"][~np.isnan(v["cagr"])] * 100, bins=60, alpha=0.4, color=col, label=lab)
    ax[0].set_title("Simulated max drawdown (%)")
    ax[1].set_title("Simulated CAGR (%)")
    ax[0].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "03_monte_carlo.png")
    plt.close(fig)

    ppy = df.attrs["ppy"]
    tail = df.index[-min(len(df), ppy * 10):]
    fig, ax1 = plt.subplots(figsize=(11, 3.8))
    ax1.plot(df["price"].loc[tail], color="black", lw=1.1)
    ax1.set_title(f"Last 10 years: price and strategy weight (latest {df.index[-1]:%Y-%m-%d})")
    ax2 = ax1.twinx()
    ax2.fill_between(tail, 0, w_def.reindex(tail).fillna(0) * 100, step="post", color="#d62728", alpha=0.2)
    ax2.set_ylim(0, 300)
    ax2.set_yticks([0, 50, 100])
    ax2.set_ylabel("weight (%)", color="#d62728")
    fig.tight_layout()
    fig.savefig(out / "04_now.png")
    plt.close(fig)


def write_report(out, res, name, averaged, a) -> None:
    icon = {"통과": "✅ 통과", "주의": "⚠️ 주의", "실패": "❌ 실패", "무효": "⛔ 무효"}
    V = res["verdict"]
    n_pass = sum(v["판정"] == "통과" for v in V)
    n_fail = sum(v["판정"] == "실패" for v in V)
    p = res["periods"]
    L = [f"# 전략 검증 보고서: {name}", "",
         f"- 데이터: {res['data_source']}, {res['frequency']}",
         f"- 평가 기간: {p['평가 시작']} ~ {p['끝']} (연습: ~{p['표본 외 시작']} 전 / 실전 시험: {p['표본 외 시작']} ~)",
         f"- 기본 설정: `{res['default']}` / 거래비용 {a.cost * 100:.2f}% / 현금 이자 {a.cash_rate * 100:.1f}%",
         "", (f"## 판정 요약: ⛔ 무효 (미래 데이터를 쓰는 규칙)" if res["lookahead_leaks"] else
              f"## 판정 요약: {len(V)}개 검사 중 통과 {n_pass}, 주의 {sum(v['판정'] == '주의' for v in V)}, 실패 {n_fail}"), "",
         "| 단계 | 검사 | 판정 | 근거 |", "|---|---|---|---|"]
    L += [f"| {v['단계']} | {v['검사']} | {icon[v['판정']]} | {v['설명']} |" for v in V]
    if averaged:
        L += ["", "> ⚠️ 월평균 가격 데이터입니다. 평균을 내면 추세가 실제보다 매끄러워 보여 추세추종에 유리하게 나옵니다. "
              "'한 칸 늦게' 결과를 현실에 더 가까운 값으로 보세요."]
    if res["lookahead_leaks"]:
        L += ["", "> ❌ **미래 보기 발견**: 아래 숫자는 믿을 수 없습니다. 전략 코드를 먼저 고치세요.", "",
              "```", json.dumps(res["lookahead_leaks"][:5], ensure_ascii=False, indent=1), "```"]
    L += ["", "## 1. 전체 기간 성적표", "", table(res["full"]), "![](01_equity.png)", "",
          "## 2. 실전 시험 (표본 외)", "", table(res["oos"]), ""]
    rb = res["robust"]
    L += ["## 3. 견고성 (설정 조합 전부)", "",
          f"- 조합 수: {rb['조합 수']}",
          f"- 실전에서 사서 보유보다 샤프가 높은 조합: **{rb['실전 샤프 > 사서보유 비율']:.0%}**",
          f"- 실전에서 사서 보유보다 낙폭이 작은 조합: {rb['실전 MDD < 사서보유 비율']:.0%}",
          f"- 실전 샤프 범위: {rb['실전 샤프 최소/중앙/최대'][0]:.2f} ~ {rb['실전 샤프 최소/중앙/최대'][2]:.2f} "
          f"(중앙 {rb['실전 샤프 최소/중앙/최대'][1]:.2f})",
          f"- 연습 1등 설정 `{rb['연습 1등 설정']}` → 실전 **{rb['연습 1등의 실전 순위']}등** / {rb['조합 수']}",
          f"- 연습-실전 순위상관: **{rb['연습-실전 순위상관']:+.2f}** (음수면 과최적화 위험)", "",
          "![](02_robustness.png)", "", "## 4. 거래비용", "", "| 비용 | CAGR | 샤프 |", "|---|---|---|"]
    L += [f"| {k} | {v['CAGR'] * 100:.1f}% | {v['샤프']:.2f} |" for k, v in res["cost"].items()]
    L += ["", "## 5. 시기별", "", "| 시기 | 전략 샤프 | 사서보유 샤프 | 전략 MDD | 사서보유 MDD | 전략 CAGR | 같은위험 사서보유 CAGR |",
          "|---|---|---|---|---|---|---|"]
    L += [f"| {k} | {v['전략 샤프']:.2f} | {v['사서보유 샤프']:.2f} | {v['전략 MDD'] * 100:.1f}% | "
          f"{v['사서보유 MDD'] * 100:.1f}% | {v['전략 CAGR'] * 100:.1f}% | {v['같은위험 사서보유 CAGR'] * 100:.1f}% |"
          for k, v in res["subperiods"].items()]
    if res["crises"]:
        L += ["", "## 6. 위기 구간 누적 수익률 (미국 주식 기준 사건)", "", f"| 사건 | 사서 보유 | {name} |", "|---|---|---|"]
        L += [f"| {k} | {v['사서 보유'] * 100:.1f}% | {v[name] * 100:.1f}% |" for k, v in res["crises"].items()]
    L += ["", f"## 7. 몬테카를로 ({res['mc_years']}년 투자를 {a.sims:,}번)", "",
          "| | CAGR 중앙 | CAGR 하위5% | MDD 중앙 | MDD 최악5% | -30% 이상 확률 | -40% 이상 확률 |", "|---|---|---|---|---|---|---|"]
    L += [f"| {k} | {v['CAGR 중앙값'] * 100:.1f}% | {v['CAGR 하위5%'] * 100:.1f}% | {v['MDD 중앙값'] * 100:.0f}% | "
          f"{v['MDD 최악5%'] * 100:.0f}% | {v['MDD -30% 이상 확률']:.0%} | {v['MDD -40% 이상 확률']:.0%} |"
          for k, v in res["monte_carlo"].items()]
    t = res["today"]

    def pct0(v):
        return "-" if v is None else f"{v * 100:.0f}%"
    recent = ", ".join(f"{x['날짜']} {pct0(x['비중'])}" for x in t["최근 비중"])
    L += ["", "![](03_monte_carlo.png)", "", "## 8. 오늘의 신호", "",
          f"- 기준일 {t['기준일']}, 가격 {t['가격']:,.2f}",
          f"- 기본 설정 비중: **{pct0(t['기본설정 비중'])}**",
          f"- 전체 조합 중 지금 보유 중인 비율: {pct0(t['보유 중인 조합 비율'])}",
          f"- 최근 비중: {recent}", "", "![](04_now.png)", ""]
    (out / "report.md").write_text("\n".join(L))


if __name__ == "__main__":
    main()
