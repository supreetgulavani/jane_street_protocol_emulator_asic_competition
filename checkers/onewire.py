"""############################################################
# Filename: onewire.py
# Description:  1-Wire slot timing checker (standard speed)
# Counters: length of every low pulse the controller makes and the distance
# between slot starts. Limits from Maxim/ADI application note 126, "1-Wire
# Communication Through Software", standard-speed table, and the DS18B20
# datasheet's time-slot section:
#
#  write-1 / read low time   1 .. 15 us
#  write-0 low time          60 .. 120 us
#  reset low time            >= 480 us
#  slot length               >= 60 us plus 1 us recovery
#
# Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
# Revision Date: 11/30/2026
############################################################"""

def check_onewire(low_times_ns, slot_periods_ns):
    bad = []
    kinds = {"one": 0, "zero": 0, "reset": 0}
    for t in low_times_ns:
        us = t / 1000
        if 1 <= us <= 15:
            kinds["one"] += 1
        elif 60 <= us <= 120:
            kinds["zero"] += 1
        elif us >= 480:
            kinds["reset"] += 1
        else:
            bad.append(f"low pulse of {us:.1f} us is not a legal slot")
    for p in slot_periods_ns:
        if p / 1000 < 61:
            bad.append(f"slot of {p / 1000:.1f} us is shorter than 61 us")
    assert not bad, "1-Wire timing: " + "; ".join(bad[:5])
    return kinds
