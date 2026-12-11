"""예시 1: 이동평균 추세추종 (가격이 n기간 평균 위면 100%, 아래면 0%)"""
PARAMS = {"n": [3, 4, 5, 6, 8, 10, 12, 15, 18]}   # 월봉 기준. 일봉이면 [50, 100, 150, 200, 250] 등
DEFAULT = {"n": 10}


def weights(df, n):
    sma = df["price"].rolling(n).mean()
    return (df["price"] > sma).astype(float).where(sma.notna())
