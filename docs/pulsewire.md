# PULSEWIRE: a protocol invented to test the flexibility claim

This protocol did not exist when the REFLEX RTL was written. It was specified
here first, then modelled in Python (`test/models/pulsewire.py`), then written
as a rule program (`programs/pulsewire.rfx`). The three were written
separately and the program is verified against the model. No RTL changed.

## Wires

| Wire | Driven by | Idle | Notes |
|---|---|---|---|
| F (frame) | requester | high | low for the whole exchange |
| D (data) | both, open-drain with pull-up | high | one direction at a time |

## Bits

A bit is one low pulse on D.

| Bit | Low time | Accepted on receive |
|---|---|---|
| 0 | 1 µs | shorter than 2 µs |
| 1 | 3 µs | 2 µs or longer |

Falling edges of consecutive bits are one **bit period P** apart. The
requester picks P freely, anywhere from 5 µs to 600 µs, and does not announce
it. Bytes go most significant bit first.

## Exchange

1. The requester pulls F low, waits at least 1 µs, and sends 8 bits at its
   period P.
2. The responder measures P as the distance between the last two falling
   edges of the request.
3. The responder's first falling edge comes **2 P after the rising edge that
   ends the last request pulse**, within ±(P/20 + 200 ns).
4. The responder sends 8 bits at the same period P, within ±2%.
5. The requester raises F. Raising F early aborts the exchange.

What makes it awkward for a fixed-function engine: the bit value is a pulse
width, the reply timing is derived from a quantity measured on the wire
during this very exchange, and the turnaround is defined relative to an edge
rather than a clock.
