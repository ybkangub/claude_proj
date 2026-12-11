# 예시 전략

| 파일 | 규칙 | 비교전략 |
|---|---|---|
| `trend_sma.py` | 가격 > n기간 이동평균이면 100%, 아니면 0% | 없음 (사서 보유와 비교) |
| `trend_voltarget.py` | 위 + 비중 = 목표변동성 ÷ 최근 변동성 (최대 100%) | 단순 10개월 추세추종 |

시험해 보기 (S&P 500 월간, 1950년부터 실전 시험):

```bash
python3 scripts/validate.py --data data/sp500_shiller_monthly.csv --strategy examples/trend_voltarget.py --split 1950-01-01 --out /tmp/vt
```

예상 결과: 11개 검사 중 통과 9, 주의 1, 실패 1. 실패는 "더 단순한 비교전략보다 나음"으로, 변동성 조절을 더해도 1950년 이후에는 단순 추세추종을 같은 위험에서 이기지 못했다는 뜻이다.
