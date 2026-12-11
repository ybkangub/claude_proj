"""예시 2: 추세추종 + 변동성 타기팅 (흔들릴 때 비중 줄이기). 비교전략 = 단순 추세추종"""
import numpy as np

PARAMS = {"n": [6, 8, 10, 12], "target": [0.06, 0.08, 0.10, 0.12, 0.15, 0.20], "lookback": [3, 6, 9, 12, 18, 24]}
DEFAULT = {"n": 10, "target": 0.12, "lookback": 12}


def weights(df, n, target, lookback):
    ppy = df.attrs["ppy"]                      # 1년의 기간 수 (월봉 12, 일봉 252)
    sma = df["price"].rolling(n).mean()
    trend = (df["price"] > sma).astype(float)
    vol = df["ret"].rolling(lookback).std() * np.sqrt(ppy)
    w = trend * (target / vol).clip(upper=1.0)  # 최대 100%, 빚내서 투자 안 함
    return w.where(sma.notna() & vol.notna())


def benchmark(df):
    """'이것보다 나아야 손잡이를 더 단 의미가 있다': 단순 10개월 추세추종"""
    sma = df["price"].rolling(10).mean()
    return (df["price"] > sma).astype(float).where(sma.notna())
