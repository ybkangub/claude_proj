"""
trading_lab/lab.py
==================
프로 트레이더/퀀트가 전략을 검증하는 순서를 그대로 따라 하는 실험실.

  1단계  데이터 준비      : 배당까지 포함한 '총수익' 데이터 만들기
  2단계  규칙 만들기      : 추세추종(이동평균) 규칙. 감이 아니라 숫자로 정한 규칙
  3단계  백테스트         : 과거에 이 규칙대로 했다면? (미래 정보 사용 금지, 거래비용 포함)
  4단계  성적표           : 수익률(CAGR)·변동성·샤프·최대낙폭(MDD)
  5단계  표본 외 검증     : 옛날 데이터로 고른 설정을 '처음 보는' 최근 데이터에 적용
  6단계  견고성 검사      : 설정값을 바꿔도 결과가 비슷한가? (과최적화 점검)
  7단계  몬테카를로       : 운이 나빴다면 얼마나 잃을 수 있었나?
  8단계  리스크 관리      : 변동성 타기팅 + 1% 규칙 포지션 사이징
  9단계  오늘의 신호      : 지금 규칙은 뭐라고 말하나?

데이터: Robert Shiller S&P 500 월간 데이터 (1871-01 ~ 최신)
        출처 https://github.com/datasets/s-and-p-500 (ODC-PDDL, 공개 데이터)

실행: python3 trading_lab/lab.py
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
DATA = HERE / "data" / "sp500_shiller_monthly.csv"
OUT = HERE / "output"

COST = 0.001          # 매매 1회(주식↔현금 전환)당 거래비용 0.1% (수수료+슬리피지 가정)
CASH_RETURN = 0.0     # 현금 보유 시 이자 0% (보수적으로 가정 → 전략에 불리하게)
SPLIT = "1950-01-01"  # 이 날짜 이전 = 연습용(학습), 이후 = 실전 시험(표본 외)
SEED = 42


# ─────────────────────────────────────────────────────────────
# 1단계: 데이터 준비
# ─────────────────────────────────────────────────────────────
def load_data(path: Path = DATA) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["Date"]).set_index("Date")
    df = df.rename(columns={"SP500": "price", "Dividend": "div",
                            "Consumer Price Index": "cpi"})
    # 최근 몇 달은 배당 자료가 아직 없음 → 직전 값 유지(배당은 천천히 변하니까)
    df["div"] = df["div"].ffill()
    df["cpi"] = df["cpi"].ffill()
    # 총수익률 = 가격 변화 + 그 달에 받은 배당(연배당/12)
    df["ret"] = df["price"].pct_change() + (df["div"].shift(1) / 12) / df["price"].shift(1)
    df["infl"] = df["cpi"].pct_change()
    return df.dropna(subset=["ret"])


# ─────────────────────────────────────────────────────────────
# 2~3단계: 규칙 + 백테스트
# ─────────────────────────────────────────────────────────────
def trend_signal(price: pd.Series, n: int) -> pd.Series:
    """가격이 n개월 이동평균 위면 1(주식 보유), 아래면 0(현금)."""
    sma = price.rolling(n).mean()
    return (price > sma).astype(float).where(sma.notna())


def vol_target_weight(ret: pd.Series, target: float = 0.12, lookback: int = 12,
                      max_w: float = 1.0) -> pd.Series:
    """최근 변동성이 크면 비중을 줄이고, 작으면 늘린다(최대 100%, 레버리지 없음)."""
    realized = ret.rolling(lookback).std() * np.sqrt(12)
    return (target / realized).clip(upper=max_w)


def backtest(ret: pd.Series, weight: pd.Series, cost: float = COST,
             cash: float = CASH_RETURN) -> pd.Series:
    """
    weight[t] = t월 말에 '알 수 있는 정보'로 정한 비중.
    → 실제로는 다음 달(t+1)에 적용 (shift(1)) : 미래 정보 사용(룩어헤드) 금지!
    """
    w = weight.shift(1).fillna(0.0)
    turnover = w.diff().abs().fillna(w.abs())
    return w * ret + (1 - w) * cash / 12 - turnover * cost


# ─────────────────────────────────────────────────────────────
# 4단계: 성적표
# ─────────────────────────────────────────────────────────────
def drawdown(r: pd.Series) -> pd.Series:
    eq = (1 + r).cumprod()
    return eq / eq.cummax() - 1


def max_underwater_months(r: pd.Series) -> int:
    dd = drawdown(r)
    longest = cur = 0
    for v in dd:
        cur = cur + 1 if v < 0 else 0
        longest = max(longest, cur)
    return longest


def stats(r: pd.Series, infl: pd.Series | None = None, weight: pd.Series | None = None) -> dict:
    r = r.dropna()
    years = len(r) / 12
    cagr = (1 + r).prod() ** (1 / years) - 1
    vol = r.std() * np.sqrt(12)
    out = {
        "기간": f"{r.index[0]:%Y-%m} ~ {r.index[-1]:%Y-%m}",
        "연평균수익률(CAGR)": cagr,
        "연변동성": vol,
        "샤프비율": (r.mean() * 12) / vol if vol > 0 else np.nan,
        "최대낙폭(MDD)": drawdown(r).min(),
        "칼마비율(CAGR/MDD)": cagr / abs(drawdown(r).min()),
        "최악의 한 달": r.min(),
        "최장 회복기간(개월)": max_underwater_months(r),
    }
    if infl is not None:
        real = (1 + r) / (1 + infl.reindex(r.index).fillna(0)) - 1
        out["실질 CAGR(물가 차감)"] = (1 + real).prod() ** (1 / years) - 1
    if weight is not None:
        w = weight.shift(1).reindex(r.index).fillna(0)
        out["주식 보유 비중(평균)"] = w.mean()
        out["연평균 매매횟수"] = (w.diff().abs() > 0.5).sum() / years
    return out


# ─────────────────────────────────────────────────────────────
# 7단계: 몬테카를로 (블록 부트스트랩)
# ─────────────────────────────────────────────────────────────
def block_bootstrap(r: pd.Series, horizon: int = 240, block: int = 12,
                    n_sims: int = 5000, seed: int = SEED) -> tuple[np.ndarray, np.ndarray]:
    """과거 수익률을 12개월 덩어리로 섞어 '있을 법한 다른 20년'을 5000번 만든다."""
    rng = np.random.default_rng(seed)
    x = r.dropna().to_numpy()
    n_blocks = horizon // block
    starts = rng.integers(0, len(x) - block, size=(n_sims, n_blocks))
    idx = (starts[:, :, None] + np.arange(block)).reshape(n_sims, -1)
    paths = x[idx]
    eq = np.cumprod(1 + paths, axis=1)
    mdd = (eq / np.maximum.accumulate(eq, axis=1) - 1).min(axis=1)
    cagr = eq[:, -1] ** (12 / horizon) - 1
    return cagr, mdd


# ─────────────────────────────────────────────────────────────
# 8단계: 1% 규칙 포지션 사이징
# ─────────────────────────────────────────────────────────────
def position_size(account: float, entry: float, stop: float, risk_pct: float = 0.01) -> dict:
    """
    '손절가에 걸리면 계좌의 risk_pct 만큼만 잃도록' 살 수량을 계산한다.
      수량 = (계좌 × 위험%) ÷ (매수가 − 손절가)
    """
    per_share_risk = entry - stop
    if per_share_risk <= 0:
        raise ValueError("손절가는 매수가보다 낮아야 합니다.")
    risk_money = account * risk_pct
    qty = int(risk_money // per_share_risk)
    qty = min(qty, int(account // entry))  # 현금보다 많이 살 수는 없음
    return {"계좌": account, "감당할 손실(원)": risk_money, "1주당 위험(원)": per_share_risk,
            "매수 수량": qty, "투입금액": qty * entry, "계좌 대비 투입비중": qty * entry / account,
            "손절 시 실제 손실": qty * per_share_risk}


def vol_size(account: float, asset_vol: float, target_vol: float = 0.12, max_w: float = 1.0) -> dict:
    """
    변동성 타기팅 사이징: '이 종목이 연 asset_vol만큼 흔들리니,
    내 계좌가 연 target_vol만큼만 흔들리도록' 투입 비중을 정한다.
      비중 = 목표변동성 ÷ 종목변동성   (최대 max_w, 빚내서 투자 안 함)
    """
    if asset_vol <= 0:
        raise ValueError("변동성은 0보다 커야 합니다.")
    w = min(max_w, target_vol / asset_vol)
    return {"계좌": account, "종목 연변동성": asset_vol, "목표 연변동성": target_vol,
            "투입 비중": w, "투입금액": account * w, "나머지 현금": account * (1 - w)}


# ─────────────────────────────────────────────────────────────
# 실행
# ─────────────────────────────────────────────────────────────
def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def fmt_table(rows: dict[str, dict]) -> str:
    keys = list(next(iter(rows.values())).keys())
    head = "| 항목 | " + " | ".join(rows) + " |\n|---|" + "---|" * len(rows) + "\n"
    body = ""
    for k in keys:
        cells = []
        for v in rows.values():
            val = v.get(k, "")
            if isinstance(val, float):
                if k in ("샤프비율", "칼마비율(CAGR/MDD)", "연평균 매매횟수"):
                    cells.append(f"{val:.2f}")
                else:
                    cells.append(pct(val))
            else:
                cells.append(str(val))
        body += f"| {k} | " + " | ".join(cells) + " |\n"
    return head + body


def main() -> None:
    OUT.mkdir(exist_ok=True)
    df = load_data()
    ret, price, infl = df["ret"], df["price"], df["infl"]
    results: dict = {}

    # ── 2~4단계: 세 가지 방법 비교 (전체 기간) ──
    sig10 = trend_signal(price, 10)
    w_vt = (sig10 * vol_target_weight(ret)).where(sig10.notna())
    start = w_vt.first_valid_index()
    w_bh = pd.Series(1.0, index=ret.index)

    strategies = {
        "① 사서 보유(B&H)": (w_bh, ret.copy()),
        "② 10개월 추세추종": (sig10, backtest(ret, sig10)),
        "③ 추세+변동성 타기팅": (w_vt, backtest(ret, w_vt)),
    }
    full = {k: stats(r.loc[start:].iloc[1:], infl, w) for k, (w, r) in strategies.items()}
    # 정직성 점검: Shiller 가격은 '월평균' 가격이라 추세추종에 살짝 유리하게 나올 수 있다.
    # 신호를 한 달 더 늦게 실행해 그 유리함을 걷어낸 보수적 버전도 함께 본다.
    sig10_late = sig10.shift(1)
    full["④ 추세(한 달 늦게 실행)"] = stats(backtest(ret, sig10_late).loc[start:].iloc[2:], infl, sig10_late)
    results["full"] = full
    print("=== 전체 기간 ===")
    print(fmt_table(full))

    # ── 5단계: 표본 외 검증 ──
    grid = list(range(3, 19))
    ins = ret.loc[:SPLIT].index
    oos = ret.loc[SPLIT:].index
    ins_sharpe = {n: stats(backtest(ret, trend_signal(price, n)).loc[ins].iloc[n + 1:])["샤프비율"]
                  for n in grid}
    best_n = max(ins_sharpe, key=ins_sharpe.get)
    oos_rows = {
        "B&H (1950~)": stats(ret.loc[oos], infl),
        f"{best_n}개월 (1950년 이전 데이터로 선택)": stats(backtest(ret, trend_signal(price, best_n)).loc[oos], infl,
                                              trend_signal(price, best_n)),
        "10개월 (교과서 기본값)": stats(backtest(ret, sig10).loc[oos], infl, sig10),
        "추세+변동성 타기팅": stats(backtest(ret, w_vt).loc[oos], infl, w_vt),
        "10개월, 한 달 늦게 실행": stats(backtest(ret, sig10_late).loc[oos], infl, sig10_late),
    }
    results["oos"] = oos_rows
    results["best_n_in_sample"] = best_n
    print(f"=== 표본 외(1950~) — 학습기간 최적 n = {best_n} ===")
    print(fmt_table(oos_rows))

    # ── 6단계: 견고성(파라미터 민감도) ──
    sens = []
    for n in grid:
        s = trend_signal(price, n)
        r_ins = backtest(ret, s).loc[ins].iloc[n + 1:]
        r_oos = backtest(ret, s).loc[oos]
        sens.append({"n": n,
                     "sharpe_in": stats(r_ins)["샤프비율"], "sharpe_oos": stats(r_oos)["샤프비율"],
                     "mdd_oos": stats(r_oos)["최대낙폭(MDD)"], "cagr_oos": stats(r_oos)["연평균수익률(CAGR)"]})
    sens = pd.DataFrame(sens).set_index("n")
    bh_oos = stats(ret.loc[oos])
    results["sensitivity"] = sens.round(4).reset_index().to_dict(orient="records")
    results["bh_oos_sharpe"] = bh_oos["샤프비율"]
    results["bh_oos_mdd"] = bh_oos["최대낙폭(MDD)"]

    # 거래비용 민감도 (비용이 커지면 우위가 얼마나 줄어드나)
    cost_rows = {}
    for c in [0.0, 0.001, 0.005, 0.01]:
        s = stats(backtest(ret, sig10, cost=c).loc[start:].iloc[1:])
        cost_rows[f"{c*100:.1f}%"] = {"CAGR": s["연평균수익률(CAGR)"], "MDD": s["최대낙폭(MDD)"]}
    results["cost_sensitivity"] = cost_rows

    # ── 7단계: 몬테카를로 ──
    mc = {}
    for k in ["① 사서 보유(B&H)", "② 10개월 추세추종", "③ 추세+변동성 타기팅"]:
        r = strategies[k][1].loc[start:].iloc[1:]
        cagr_s, mdd_s = block_bootstrap(r)
        mc[k] = {"cagr": cagr_s, "mdd": mdd_s}
    results["monte_carlo_20y"] = {
        k: {"CAGR 중앙값": float(np.median(v["cagr"])),
            "CAGR 하위5%": float(np.percentile(v["cagr"], 5)),
            "MDD 중앙값": float(np.median(v["mdd"])),
            "MDD 최악5%": float(np.percentile(v["mdd"], 5)),
            "20년 뒤 원금손실 확률": float((v["cagr"] < 0).mean()),
            "MDD -40% 이상 겪을 확률": float((v["mdd"] <= -0.40).mean())}
        for k, v in mc.items()}

    # ── 9단계: 오늘의 신호 ──
    last = df.index[-1]
    sma10 = price.rolling(10).mean()
    vol12 = ret.rolling(12).std().iloc[-1] * np.sqrt(12)
    results["today"] = {
        "기준월": f"{last:%Y-%m}",
        "S&P500(월평균)": float(price.iloc[-1]),
        "10개월 이동평균": float(sma10.iloc[-1]),
        "이동평균 대비": float(price.iloc[-1] / sma10.iloc[-1] - 1),
        "추세신호": "보유(상승추세)" if price.iloc[-1] > sma10.iloc[-1] else "현금(하락추세)",
        "최근12개월 연변동성": float(vol12),
        "변동성타기팅 비중": float(min(1.0, 0.12 / vol12)) * float(price.iloc[-1] > sma10.iloc[-1]),
        "PE10(CAPE)": float(df["PE10"].iloc[-1]),
        "최근 6개월": [{"월": f"{d:%Y-%m}", "가격": round(float(p), 1), "SMA10": round(float(s), 1)}
                    for d, p, s in zip(df.index[-6:], price.iloc[-6:], sma10.iloc[-6:])],
    }
    print("=== 오늘의 신호 ===", json.dumps(results["today"], ensure_ascii=False, indent=1))

    # ── 8단계 예시: 1% 규칙 ──
    results["sizing_example"] = position_size(10_000_000, entry=70_000, stop=65_000, risk_pct=0.01)

    # ── 그림 ──
    make_charts(strategies, start, sens, bh_oos, mc, df, best_n)

    def conv(o):
        if isinstance(o, (np.floating, np.integer)):
            return o.item()
        raise TypeError(type(o))
    (OUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2, default=conv))
    (OUT / "tables.md").write_text(
        "## 전체 기간\n\n" + fmt_table(full) + f"\n## 표본 외 (1950~), 학습기간 최적 n={best_n}\n\n" + fmt_table(oos_rows))
    print(f"\n저장 완료 → {OUT}")


def make_charts(strategies, start, sens, bh_oos, mc, df, best_n) -> None:
    plt.rcParams.update({"figure.dpi": 110, "axes.grid": True, "grid.alpha": 0.3,
                         "axes.spines.top": False, "axes.spines.right": False})
    colors = {"① 사서 보유(B&H)": "#7f7f7f", "② 10개월 추세추종": "#1f77b4", "③ 추세+변동성 타기팅": "#d62728"}
    labels = {"① 사서 보유(B&H)": "Buy & Hold", "② 10개월 추세추종": "10-month trend",
              "③ 추세+변동성 타기팅": "Trend + vol target"}

    # 1) 누적 자산 + 낙폭
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 7.5), sharex=True,
                                   gridspec_kw={"height_ratios": [2.2, 1]})
    for k, (_, r) in strategies.items():
        r = r.loc[start:].iloc[1:]
        ax1.plot((1 + r).cumprod(), color=colors[k], lw=1.3, label=labels[k])
        ax2.plot(drawdown(r) * 100, color=colors[k], lw=0.9)
    ax1.set_yscale("log")
    ax1.set_title("Growth of $1, S&P 500 total return (log scale), 1872-2026")
    ax1.legend(loc="upper left")
    ax2.set_title("Drawdown from previous peak (%)")
    ax2.set_ylim(-90, 3)
    fig.tight_layout()
    fig.savefig(OUT / "01_equity_drawdown.png")
    plt.close(fig)

    # 2) 파라미터 민감도
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    axes[0].bar(sens.index - 0.2, sens["sharpe_in"], width=0.4, label="1872-1949 (practice)", color="#aec7e8")
    axes[0].bar(sens.index + 0.2, sens["sharpe_oos"], width=0.4, label="1950-2026 (real test)", color="#1f77b4")
    axes[0].axhline(bh_oos["샤프비율"], color="#7f7f7f", ls="--", label="Buy & Hold 1950-2026")
    axes[0].set_title(f"Sharpe ratio by moving-average length\n(in-sample best = {best_n} months)")
    axes[0].set_xlabel("moving average length (months)")
    axes[0].legend(fontsize=8)
    axes[1].bar(sens.index, sens["mdd_oos"] * 100, color="#1f77b4")
    axes[1].axhline(bh_oos["최대낙폭(MDD)"] * 100, color="#7f7f7f", ls="--", label="Buy & Hold")
    axes[1].set_title("Max drawdown 1950-2026 (%)")
    axes[1].set_xlabel("moving average length (months)")
    axes[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "02_robustness.png")
    plt.close(fig)

    # 3) 몬테카를로
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for k, v in mc.items():
        axes[0].hist(v["mdd"] * 100, bins=60, alpha=0.45, color=colors[k], label=labels[k])
        axes[1].hist(v["cagr"] * 100, bins=60, alpha=0.45, color=colors[k], label=labels[k])
    axes[0].set_title("Simulated 20-year max drawdown (%), 5,000 runs")
    axes[1].set_title("Simulated 20-year CAGR (%), 5,000 runs")
    axes[0].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "03_monte_carlo.png")
    plt.close(fig)

    # 4) 오늘의 신호: 최근 10년
    p = df["price"].loc["2016":]
    sma = df["price"].rolling(10).mean().loc["2016":]
    fig, ax = plt.subplots(figsize=(11, 4))
    ax.plot(p, color="black", lw=1.2, label="S&P 500 (monthly avg)")
    ax.plot(sma, color="#ff7f0e", lw=1.2, label="10-month moving average")
    ax.fill_between(p.index, p.min() * 0.95, p.max() * 1.05, where=p < sma, color="#d62728", alpha=0.12,
                    label="below average -> cash")
    ax.set_ylim(p.min() * 0.95, p.max() * 1.05)
    ax.set_title(f"Signal check, last month {df.index[-1]:%Y-%m}")
    ax.legend(loc="upper left")
    fig.tight_layout()
    fig.savefig(OUT / "04_signal_now.png")
    plt.close(fig)


if __name__ == "__main__":
    main()
