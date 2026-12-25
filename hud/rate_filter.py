"""Smooth only the provisional display, never counters or calibrated results."""
import math
import time

class StableRate:
    def __init__(self,tau=2.0):
        self.tau=tau;self.key=None;self.value=None;self.at=None
        self.output=None

    def update(self,key,raw,kind,now=None,*,hold=False,output=None):
        now=time.monotonic() if now is None else now
        valid=raw is not None and math.isfinite(raw) and raw>=0
        if key!=self.key or not valid or kind!='recorded_lower_bound':
            self.key=key;self.value=raw if valid else None;self.at=now
        elif hold and self.output == output and self.value is not None:
            # 冻结平滑读数，也冻结滤波器时钟，恢复后不补算等待时间。
            self.at=now
        elif self.value is None or hold:
            self.value=raw;self.at=now
        elif now>self.at:
            weight=-math.expm1(-(now-self.at)/self.tau)
            self.value+=weight*(raw-self.value);self.at=now
        self.output=output
        return self.value
