"""
1% 규칙 포지션 사이징 계산기 (프로 트레이더의 '안전벨트')

사용법:
    python3 trading_lab/sizing.py 계좌금액 매수가 손절가 [위험%]
예:
    python3 trading_lab/sizing.py 10000000 70000 65000 1
"""
import sys

from lab import position_size


def main() -> None:
    if len(sys.argv) < 4:
        print(__doc__)
        sys.exit(1)
    account, entry, stop = (float(x) for x in sys.argv[1:4])
    risk = float(sys.argv[4]) / 100 if len(sys.argv) > 4 else 0.01
    r = position_size(account, entry, stop, risk)
    print(f"계좌 {r['계좌']:,.0f}원 중 이번 매매에서 잃어도 되는 돈: {r['감당할 손실(원)']:,.0f}원 ({risk*100:.1f}%)")
    print(f"1주당 위험(매수가-손절가): {r['1주당 위험(원)']:,.0f}원")
    print(f"→ 살 수량: {r['매수 수량']:,}주  (투입 {r['투입금액']:,.0f}원, 계좌의 {r['계좌 대비 투입비중']*100:.1f}%)")
    print(f"→ 손절가에 걸리면 실제 손실: {r['손절 시 실제 손실']:,.0f}원")


if __name__ == "__main__":
    main()
