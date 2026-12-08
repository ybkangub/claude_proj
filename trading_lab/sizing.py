"""
포지션 사이징 계산기 (프로 트레이더의 '안전벨트' 두 가지)

1) 1% 규칙: 손절가에 걸리면 계좌의 1%만 잃도록 수량을 정한다
    python3 trading_lab/sizing.py 계좌금액 매수가 손절가 [위험%]
    예) python3 trading_lab/sizing.py 10000000 70000 65000 1

2) 변동성 타기팅: 계좌가 1년에 목표만큼만 흔들리도록 투입 비중을 정한다
    python3 trading_lab/sizing.py vol 계좌금액 종목연변동성% [목표변동성%]
    예) python3 trading_lab/sizing.py vol 10000000 30 12
"""
import sys

from lab import position_size, vol_size


def main() -> None:
    args = sys.argv[1:]
    if args and args[0] == "vol":
        if len(args) < 3:
            print(__doc__)
            sys.exit(1)
        account, avol = float(args[1]), float(args[2]) / 100
        target = float(args[3]) / 100 if len(args) > 3 else 0.12
        r = vol_size(account, avol, target)
        print(f"종목은 1년에 약 ±{avol*100:g}% 흔들리고, 내 계좌는 ±{target*100:g}%만 흔들리게 하고 싶다.")
        print(f"→ 투입 비중 = {target*100:g}% ÷ {avol*100:g}% = {r['투입 비중']*100:.1f}%"
              + ("  (100%가 상한, 빚내서 투자 안 함)" if r["투입 비중"] >= 1 else ""))
        print(f"→ 투입금액 {r['투입금액']:,.0f}원, 나머지 현금 {r['나머지 현금']:,.0f}원")
        return
    if len(args) < 3:
        print(__doc__)
        sys.exit(1)
    account, entry, stop = (float(x) for x in args[:3])
    risk = float(args[3]) / 100 if len(args) > 3 else 0.01
    r = position_size(account, entry, stop, risk)
    print(f"계좌 {r['계좌']:,.0f}원 중 이번 매매에서 잃어도 되는 돈: {r['감당할 손실(원)']:,.0f}원 ({risk*100:.1f}%)")
    print(f"1주당 위험(매수가-손절가): {r['1주당 위험(원)']:,.0f}원")
    print(f"→ 살 수량: {r['매수 수량']:,}주  (투입 {r['투입금액']:,.0f}원, 계좌의 {r['계좌 대비 투입비중']*100:.1f}%)")
    print(f"→ 손절가에 걸리면 실제 손실: {r['손절 시 실제 손실']:,.0f}원")


if __name__ == "__main__":
    main()
