"""
trading_lab/vol_target_lab.py
=============================
전략 ③ "추세추종 + 흔들릴 때 비중 줄이기(변동성 타기팅)"를
lab.py와 같은 순서로, 더 깐깐하게 검증한다.

규칙 (매달 말에 계산 → 다음 달에 적용)
  1) 가격이 n개월 이동평균 아래면 → 주식 0% (현금)
  2) 위면 → 주식 비중 = 목표변동성 ÷ 최근 L개월 변동성  (최대 100%, 빚내서 투자 안 함)

이 전략은 손잡이가 3개(n, 목표변동성, L)라서 '우연히 잘 맞는 조합'을 고를 위험이
추세추종 하나짜리보다 크다. 그래서 추가로 확인한다:
  - 같은 위험 수준 비교 : "그냥 주식을 덜 들고 있는 것"과 무엇이 다른가?
  - 3차원 견고성 검사   : 144개 조합(4×6×6) 중 몇 개가 처음 보는 데이터에서도 통했나?
  - 리밸런싱 밴드      : 비중을 매달 조금씩 바꾸는 비용을 줄이는 방법
  - 위기 구간 성적표    : 대공황, 오일쇼크, 닷컴, 금융위기, 코로나, 2022년

실행: python3 trading_lab/vol_target_lab.py
"""
from __future__ import annotations

import itertools
import json

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from lab import (OUT, SPLIT, backtest, block_bootstrap, drawdown, fmt_table,  # noqa: E402
                 load_data, stats, trend_signal, vol_target_weight)

OUT_VT = OUT / "vol_target"

DEFAULT = {"n": 10, "target": 0.12, "lookback": 12}
GRID_N = [6, 8, 10, 12]
GRID_TARGET = [0.06, 0.08, 0.10, 0.12, 0.15, 0.20]
GRID_LOOKBACK = [3, 6, 9, 12, 18, 24]

CRISES = {
    "대공황 1929-32": ("1929-09", "1932-06"),
    "1937-38 폭락": ("1937-03", "1938-03"),
    "오일쇼크 1973-74": ("1973-01", "1974-09"),
    "닷컴붕괴 2000-02": ("2000-09", "2002-09"),
    "금융위기 2007-09": ("2007-10", "2009-02"),
    "코로나 2020": ("2020-01", "2020-03"),
    "2022 금리충격": ("2022-01", "2022-09"),
    "(반등) 2009-03~2010-03": ("2009-03", "2010-03"),
    "(반등) 2020-04~2021-03": ("2020-04", "2021-03"),
}


def vt_weight(price: pd.Series, ret: pd.Series, n: int, target: float, lookback: int) -> pd.Series:
    sig = trend_signal(price, n)
    w = sig * vol_target_weight(ret, target, lookback)
    return w.where(sig.notna() & w.notna())


def apply_band(w: pd.Series, band: float = 0.10) -> pd.Series:
    """비중 변화가 band(예: 10%p)보다 작으면 그냥 둔다. 추세 이탈(0%)과 신규 진입은 항상 실행."""
    out, cur = [], 0.0
    for x in w.to_numpy():
        if np.isnan(x):
            out.append(np.nan)
            continue
        if x == 0 or cur == 0 or abs(x - cur) >= band:
            cur = x
        out.append(cur)
    return pd.Series(out, index=w.index)


def turnover_per_year(w: pd.Series) -> float:
    w = w.dropna()
    return float(w.diff().abs().sum() / (len(w) / 12))


def period_return(r: pd.Series, a: str, b: str) -> float:
    x = r.loc[a:b]
    return float((1 + x).prod() - 1)


def main() -> None:
    OUT_VT.mkdir(parents=True, exist_ok=True)
    df = load_data()
    ret, price, infl = df["ret"], df["price"], df["infl"]
    res: dict = {"default": DEFAULT}

    # ── 기본 설정 전략들 ──
    w_tr = trend_signal(price, DEFAULT["n"])
    w_vt = vt_weight(price, ret, **DEFAULT)
    start = w_vt.first_valid_index()
    w_bh = pd.Series(1.0, index=ret.index)

    r_tr = backtest(ret, w_tr)
    r_vt = backtest(ret, w_vt)
    full_idx = ret.loc[start:].index[1:]

    # 같은 위험 비교: 추세추종을 '항상 c배'만 들고 있게 해서 변동성을 ③과 똑같이 맞춤.
    # (c는 1950년 이전 데이터로만 정한다 → 1950년 이후 비교는 공정)
    ins = ret.loc[:SPLIT].index
    ins_idx = full_idx[full_idx < pd.Timestamp(SPLIT)]
    c = float(r_vt.loc[ins_idx].std() / r_tr.loc[ins_idx].std())
    w_eq = w_tr * c
    r_eq = backtest(ret, w_eq)
    res["equal_risk_c"] = c

    # 정직성 점검: 한 달 늦게 실행 / 리밸런싱 밴드
    w_vt_late = w_vt.shift(1)
    r_vt_late = backtest(ret, w_vt_late)
    w_vt_band = apply_band(w_vt, 0.10)
    r_vt_band = backtest(ret, w_vt_band)

    book = {
        "① 사서 보유": (w_bh, ret.copy()),
        "② 10개월 추세": (w_tr, r_tr),
        "③ 추세+변동성(기본)": (w_vt, r_vt),
        f"⑤ ②를 {c:.0%}만 보유(같은 위험)": (w_eq, r_eq),
        "③-a 한 달 늦게 실행": (w_vt_late, r_vt_late),
        "③-b 10%p 밴드 리밸런싱": (w_vt_band, r_vt_band),
    }

    def table(idx) -> dict:
        rows = {}
        for k, (w, r) in book.items():
            s = stats(r.loc[idx], infl, w)
            s["연간 회전율(비중 변화 합)"] = turnover_per_year(w.loc[idx[0]:idx[-1]]) if k != "① 사서 보유" else 0.0
            rows[k] = s
        return rows

    full = table(full_idx[1:])
    oos_idx = ret.loc[SPLIT:].index
    oos_fixed = table(oos_idx)
    res["full"], res["oos_fixed"] = full, oos_fixed
    print("=== 전체 기간 ===\n" + fmt_table(full))

    # ── 5단계: 표본 외 검증 — 1950년 이전 데이터로 최적 조합 고르기 ──
    combos = list(itertools.product(GRID_N, GRID_TARGET, GRID_LOOKBACK))
    rows = []
    max_warm = max(GRID_N + GRID_LOOKBACK) + 2
    ins_eval = ret.index[max_warm:][ret.index[max_warm:] < pd.Timestamp(SPLIT)]
    for n, t, lb in combos:
        w = vt_weight(price, ret, n, t, lb)
        r = backtest(ret, w)
        si, so = stats(r.loc[ins_eval]), stats(r.loc[oos_idx])
        rows.append({"n": n, "target": t, "lookback": lb,
                     "sharpe_in": si["샤프비율"], "mdd_in": si["최대낙폭(MDD)"],
                     "sharpe_oos": so["샤프비율"], "mdd_oos": so["최대낙폭(MDD)"],
                     "cagr_oos": so["연평균수익률(CAGR)"], "calmar_oos": so["칼마비율(CAGR/MDD)"],
                     "turnover_oos": turnover_per_year(w.loc[oos_idx])})
    grid = pd.DataFrame(rows)
    grid.round(4).to_csv(OUT_VT / "grid_all_combos.csv", index=False)

    best = grid.loc[grid["sharpe_in"].idxmax()]
    bn, bt, bl = int(best["n"]), float(best["target"]), int(best["lookback"])
    w_best = vt_weight(price, ret, bn, bt, bl)
    tr_oos = stats(r_tr.loc[oos_idx])
    bh_oos = stats(ret.loc[oos_idx])

    oos_sel = {
        "① 사서 보유": stats(ret.loc[oos_idx], infl),
        "② 10개월 추세": stats(r_tr.loc[oos_idx], infl, w_tr),
        f"③ 과거로 고른 조합 (n={bn}, 목표 {bt:.0%}, L={bl})": stats(backtest(ret, w_best).loc[oos_idx], infl, w_best),
        "③ 기본 조합 (n=10, 12%, L=12)": stats(r_vt.loc[oos_idx], infl, w_vt),
        f"⑤ 같은 위험의 ② ({c:.0%} 보유)": stats(r_eq.loc[oos_idx], infl, w_eq),
    }
    res["oos_selected"] = oos_sel
    res["best_in_sample"] = {"n": bn, "target": bt, "lookback": bl,
                             "rank_oos_sharpe": int((grid["sharpe_oos"] > best["sharpe_oos"]).sum() + 1),
                             "n_combos": len(grid)}
    print(f"=== 표본 외(1950~) — 학습기간 최적 조합 n={bn}, target={bt}, L={bl} ===\n" + fmt_table(oos_sel))

    # ── 6단계: 견고성 ──
    robust = {
        "조합 수": len(grid),
        "OOS 샤프 > 사서보유": float((grid["sharpe_oos"] > bh_oos["샤프비율"]).mean()),
        "OOS 샤프 > 10개월 추세": float((grid["sharpe_oos"] > tr_oos["샤프비율"]).mean()),
        "OOS MDD가 사서보유의 절반보다 작음": float((grid["mdd_oos"] > bh_oos["최대낙폭(MDD)"] / 2).mean()),
        "OOS 샤프 최소/중앙/최대": [float(grid["sharpe_oos"].min()), float(grid["sharpe_oos"].median()),
                               float(grid["sharpe_oos"].max())],
        "OOS MDD 최악/중앙/최선": [float(grid["mdd_oos"].min()), float(grid["mdd_oos"].median()),
                              float(grid["mdd_oos"].max())],
        "학습·실전 샤프 순위 상관(스피어만)": float(grid["sharpe_in"].rank().corr(grid["sharpe_oos"].rank())),
    }
    # 목표 변동성별 평균 (n, L 평균)
    by_target = grid.groupby("target")[["sharpe_oos", "mdd_oos", "cagr_oos", "turnover_oos"]].mean()
    by_lookback = grid.groupby("lookback")[["sharpe_oos", "mdd_oos", "cagr_oos", "turnover_oos"]].mean()
    res["robustness"] = robust
    res["by_target"] = by_target.round(4).reset_index().to_dict(orient="records")
    res["by_lookback"] = by_lookback.round(4).reset_index().to_dict(orient="records")
    res["tr_oos_sharpe"], res["bh_oos_sharpe"] = tr_oos["샤프비율"], bh_oos["샤프비율"]
    print("=== 견고성 ===", json.dumps(robust, ensure_ascii=False, indent=1))
    print(by_target.round(3).to_string())
    print(by_lookback.round(3).to_string())

    # ── 거래비용 민감도 (변동성 타기팅은 매달 조금씩 사고팔아서 비용에 더 민감할 수 있음) ──
    cost_rows = {}
    for cst in [0.0, 0.001, 0.005, 0.01]:
        cost_rows[f"{cst * 100:.1f}%"] = {
            k: stats(backtest(ret, w, cost=cst).loc[full_idx[1:]])["연평균수익률(CAGR)"]
            for k, w in [("② 추세", w_tr), ("③ 기본", w_vt), ("③-b 밴드", w_vt_band)]}
    res["cost_sensitivity"] = cost_rows
    print("=== 비용 ===", json.dumps(cost_rows, ensure_ascii=False, indent=1))

    # ── 기간별로 쪼개 보기: 이점이 '언제' 생겼나? ──
    periods = {"1872-1928": ("1872-03", "1928-12"), "1929-1949 (대공황기)": ("1929-01", "1949-12"),
               "1950-1999": ("1950-01", "1999-12"), "2000-2026": ("2000-01", "2026-12")}
    sub = {}
    for pname, (a, b) in periods.items():
        sub[pname] = {}
        for k in ["② 10개월 추세", "③ 추세+변동성(기본)", f"⑤ ②를 {c:.0%}만 보유(같은 위험)"]:
            s_ = stats(book[k][1].loc[a:b])
            sub[pname][k] = {"샤프": s_["샤프비율"], "CAGR": s_["연평균수익률(CAGR)"], "MDD": s_["최대낙폭(MDD)"]}
    res["subperiods"] = sub
    print("=== 기간별 ===", json.dumps(sub, ensure_ascii=False, indent=1))

    # ── 위기 구간 ──
    crisis = {}
    for name, (a, b) in CRISES.items():
        crisis[name] = {k: period_return(book[k][1], a, b)
                        for k in ["① 사서 보유", "② 10개월 추세", "③ 추세+변동성(기본)"]}
    res["crises"] = crisis
    print("=== 위기 ===", json.dumps(crisis, ensure_ascii=False, indent=1))

    # ── 7단계: 몬테카를로 ──
    mc = {}
    mc_keys = ["① 사서 보유", "② 10개월 추세", "③ 추세+변동성(기본)", f"⑤ ②를 {c:.0%}만 보유(같은 위험)",
               "③-a 한 달 늦게 실행"]
    for k in mc_keys:
        cg, md = block_bootstrap(book[k][1].loc[full_idx[1:]])
        mc[k] = {"cagr": cg, "mdd": md}
    res["monte_carlo_20y"] = {
        k: {"CAGR 중앙값": float(np.median(v["cagr"])), "CAGR 하위5%": float(np.percentile(v["cagr"], 5)),
            "MDD 중앙값": float(np.median(v["mdd"])), "MDD 최악5%": float(np.percentile(v["mdd"], 5)),
            "MDD -30% 이상 확률": float((v["mdd"] <= -0.30).mean()),
            "MDD -40% 이상 확률": float((v["mdd"] <= -0.40).mean())}
        for k, v in mc.items()}
    print("=== 몬테카를로 ===", json.dumps(res["monte_carlo_20y"], ensure_ascii=False, indent=1))

    # ── 9단계: 오늘의 신호 ──
    sma = price.rolling(DEFAULT["n"]).mean()
    above = bool(price.iloc[-1] > sma.iloc[-1])
    vol_by_lb = {lb: float(ret.rolling(lb).std().iloc[-1] * np.sqrt(12)) for lb in GRID_LOOKBACK}
    res["today"] = {
        "기준월": f"{df.index[-1]:%Y-%m}",
        "가격": float(price.iloc[-1]), "10개월 이동평균": float(sma.iloc[-1]),
        "추세": "위(보유)" if above else "아래(현금)",
        "최근 변동성(L별)": vol_by_lb,
        "목표 12% 기준 비중(L별)": {lb: (min(1.0, 0.12 / v) if above else 0.0) for lb, v in vol_by_lb.items()},
        f"과거로 고른 조합 비중 (n={bn},{bt:.0%},L={bl})": float(w_best.iloc[-1]),
        "최근 12개월 비중": [{"월": f"{d:%Y-%m}", "비중": round(float(x), 3)}
                       for d, x in zip(w_vt.index[-12:], w_vt.iloc[-12:])],
    }
    print("=== 오늘 ===", json.dumps(res["today"], ensure_ascii=False, indent=1))

    make_charts(df, book, c, full_idx, grid, bh_oos, tr_oos, mc, w_vt, bn, bt, bl)

    def conv(o):
        if isinstance(o, (np.floating, np.integer)):
            return o.item()
        if isinstance(o, np.bool_):
            return bool(o)
        raise TypeError(type(o))
    (OUT_VT / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=conv))
    (OUT_VT / "tables.md").write_text("## 전체 기간\n\n" + fmt_table(full)
                                      + "\n## 표본 외 1950~ (고정 설정)\n\n" + fmt_table(oos_fixed)
                                      + f"\n## 표본 외 1950~ (학습기간 최적 n={bn}, {bt:.0%}, L={bl})\n\n"
                                      + fmt_table(oos_sel))
    print(f"\n저장 완료 → {OUT_VT}")


def make_charts(df, book, c, full_idx, grid, bh_oos, tr_oos, mc, w_vt, bn, bt, bl) -> None:
    plt.rcParams.update({"figure.dpi": 110, "axes.grid": True, "grid.alpha": 0.3,
                         "axes.spines.top": False, "axes.spines.right": False})
    eq_key = f"⑤ ②를 {c:.0%}만 보유(같은 위험)"
    style = {"① 사서 보유": ("Buy & Hold", "#7f7f7f"), "② 10개월 추세": ("10-month trend", "#1f77b4"),
             "③ 추세+변동성(기본)": ("Trend + vol target", "#d62728"),
             eq_key: (f"Trend at constant {c:.0%} (same risk)", "#2ca02c"),
             "③-a 한 달 늦게 실행": ("Trend + vol target, 1-month delay", "#ff9896")}

    # 1) 누적 + 낙폭 + 비중
    fig, axes = plt.subplots(3, 1, figsize=(11, 9.5), sharex=True, gridspec_kw={"height_ratios": [2.2, 1, 0.9]})
    for k, (lab, col) in style.items():
        r = book[k][1].loc[full_idx[1:]]
        ls = "--" if k == "③-a 한 달 늦게 실행" else "-"
        axes[0].plot((1 + r).cumprod(), color=col, lw=1.2, ls=ls, label=lab)
        if k in ("① 사서 보유", "③ 추세+변동성(기본)", eq_key):
            axes[1].plot(drawdown(r) * 100, color=col, lw=0.9)
    axes[0].set_yscale("log")
    axes[0].set_title("Growth of $1 (log scale), 1872-2026")
    axes[0].legend(loc="upper left", fontsize=8)
    axes[1].set_title("Drawdown (%): Buy & Hold / Trend + vol target / same-risk trend")
    w = w_vt.loc[full_idx[1:]]
    axes[2].fill_between(w.index, 0, w * 100, color="#d62728", alpha=0.35, step="post")
    axes[2].set_title("Trend + vol target: stock weight (%)")
    axes[2].set_ylim(0, 105)
    fig.tight_layout()
    fig.savefig(OUT_VT / "01_equity_drawdown_weight.png")
    plt.close(fig)

    # 2) 견고성 히트맵 (n=10 고정, 목표변동성 × 룩백)
    g = grid[grid["n"] == 10]
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.2))
    for ax, col, title, cmap, fmt in [
        (axes[0], "sharpe_in", "Sharpe 1872-1949 (practice)", "Blues", "{:.2f}"),
        (axes[1], "sharpe_oos", f"Sharpe 1950-2026 (real test)\nB&H {bh_oos['샤프비율']:.2f}, trend {tr_oos['샤프비율']:.2f}",
         "Blues", "{:.2f}"),
        (axes[2], "mdd_oos", f"Max drawdown 1950-2026 (%)\nB&H {bh_oos['최대낙폭(MDD)']*100:.0f}%", "Reds_r", "{:.0f}")]:
        piv = g.pivot(index="target", columns="lookback", values=col)
        vals = piv.values * (100 if col == "mdd_oos" else 1)
        im = ax.imshow(vals, cmap=cmap, aspect="auto", origin="lower")
        ax.set_xticks(range(len(piv.columns)), piv.columns)
        ax.set_yticks(range(len(piv.index)), [f"{t:.0%}" for t in piv.index])
        ax.set_xlabel("volatility lookback L (months)")
        ax.set_ylabel("target volatility")
        ax.set_title(title, fontsize=10)
        ax.grid(False)
        for i in range(vals.shape[0]):
            for j in range(vals.shape[1]):
                rgb = im.cmap(im.norm(vals[i, j]))[:3]
                dark = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2] < 0.5
                ax.text(j, i, fmt.format(vals[i, j]), ha="center", va="center", fontsize=7.5,
                        color="white" if dark else "black")
        fig.colorbar(im, ax=ax, shrink=0.8)
    fig.suptitle("Robustness map, moving average n = 10", fontsize=11)
    fig.tight_layout()
    fig.savefig(OUT_VT / "02_robustness_heatmap.png")
    plt.close(fig)

    # 3) 학습 vs 실전 산점도 (320개 조합 전체)
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    sc = axes[0].scatter(grid["sharpe_in"], grid["sharpe_oos"], c=grid["target"] * 100, cmap="viridis", s=14)
    best = grid[(grid["n"] == bn) & (grid["target"] == bt) & (grid["lookback"] == bl)]
    axes[0].scatter(best["sharpe_in"], best["sharpe_oos"], marker="*", s=220, color="red",
                    label=f"in-sample best (n={bn}, {bt:.0%}, L={bl})")
    axes[0].axhline(bh_oos["샤프비율"], color="#7f7f7f", ls="--", label="B&H 1950-2026")
    axes[0].axhline(tr_oos["샤프비율"], color="#1f77b4", ls=":", label="10-month trend 1950-2026")
    axes[0].set_xlabel("Sharpe 1872-1949 (practice)")
    axes[0].set_ylabel("Sharpe 1950-2026 (real test)")
    axes[0].set_title(f"All {len(grid)} parameter combos")
    axes[0].legend(fontsize=7)
    fig.colorbar(sc, ax=axes[0], label="target vol (%)")
    axes[1].scatter(grid["mdd_oos"] * 100, grid["cagr_oos"] * 100, c=grid["target"] * 100, cmap="viridis", s=14)
    axes[1].scatter([bh_oos["최대낙폭(MDD)"] * 100], [bh_oos["연평균수익률(CAGR)"] * 100], color="#7f7f7f",
                    marker="s", s=60, label="Buy & Hold")
    axes[1].scatter([tr_oos["최대낙폭(MDD)"] * 100], [tr_oos["연평균수익률(CAGR)"] * 100], color="#1f77b4",
                    marker="D", s=60, label="10-month trend")
    axes[1].set_xlabel("max drawdown 1950-2026 (%)")
    axes[1].set_ylabel("CAGR 1950-2026 (%)")
    axes[1].set_title("Return vs pain trade-off (color = target vol)")
    axes[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT_VT / "03_in_vs_out_of_sample.png")
    plt.close(fig)

    # 4) 몬테카를로
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for k, v in mc.items():
        if k == "③-a 한 달 늦게 실행":
            continue
        lab, col = style[k]
        axes[0].hist(v["mdd"] * 100, bins=60, alpha=0.4, color=col, label=lab)
        axes[1].hist(v["cagr"] * 100, bins=60, alpha=0.4, color=col, label=lab)
    axes[0].set_title("Simulated 20-year max drawdown (%), 5,000 runs")
    axes[1].set_title("Simulated 20-year CAGR (%), 5,000 runs")
    axes[0].legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(OUT_VT / "04_monte_carlo.png")
    plt.close(fig)

    # 5) 최근 10년 비중
    w = w_vt.loc["2016":]
    p = df["price"].loc["2016":]
    fig, ax1 = plt.subplots(figsize=(11, 4))
    ax1.plot(p, color="black", lw=1.1, label="S&P 500")
    ax1.plot(df["price"].rolling(10).mean().loc["2016":], color="#ff7f0e", lw=1.1, label="10-month average")
    ax1.legend(loc="upper left")
    ax2 = ax1.twinx()
    ax2.fill_between(w.index, 0, w * 100, color="#d62728", alpha=0.18, step="post")
    ax2.set_ylim(0, 300)
    ax2.set_yticks([0, 50, 100])
    ax2.set_ylabel("stock weight (%)", color="#d62728")
    ax1.set_title(f"Trend + vol target weight, 2016-{df.index[-1]:%Y-%m}")
    fig.tight_layout()
    fig.savefig(OUT_VT / "05_weight_now.png")
    plt.close(fig)


if __name__ == "__main__":
    main()
