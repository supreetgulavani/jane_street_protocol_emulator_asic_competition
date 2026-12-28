"""sigrok's protocol decoders as an outside check on the bus traffic.

The bus models in test/models were written from the protocol definitions for
this project. sigrok (libsigrokdecode, sigrok.org) is a separate open-source
project whose decoders are used on real logic-analyser captures. With
REFLEX_SIGROK=1 the bench records the pins on every clock edge, and a test's
b.sigrok(...) call writes that capture as a raw logic file, decodes it with
sigrok-cli and the protocol's own sigrok decoder, and asserts that sigrok reads
the same values the test sent or expected. Without REFLEX_SIGROK the calls do
nothing, so the normal suite does not change.

sigrok-cli comes from $SIGROK_CLI if set, else from PATH (Debian and Ubuntu:
apt install sigrok-cli).

Channels of the capture, one sample a clock cycle, 4 bytes a sample (32
channels, 24-31 unused: libsigrok 0.5.2 reads a raw file in 4 MiB chunks and
loses its place where a sample straddles two of them, as a 3-byte sample
does; the decoders then misread everything after the first 1.4 million
samples):
   0-7   uio[0..7], the line as the bus sees it: low when the chip or the
         outside world pulls it low, else high (the bench's pull-up)
   8-15  ui_in[0..7] as the outside world drives it: 8 TCK, 9 TMS, 10 TDI,
         in[0..4] at 11-15
  16-23  uo_out[0..7]: 16 TDO, 17 EVENT, 18 ERROR, out[0..4] at 19-23
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

ENABLED = os.environ.get("REFLEX_SIGROK", "0") not in ("", "0")
OUT_DIR = Path(__file__).resolve().parent / "sigrok_out"
count = 0                 # checks run so far, for capture file names


def channel(pin):
    """Capture channel of a pin name: uio0..7, in0..4, out0..4, tck, tms,
    tdi, tdo, evt, err."""
    fixed = {"tck": 8, "tms": 9, "tdi": 10, "tdo": 16, "evt": 17, "err": 18}
    if pin in fixed:
        return fixed[pin]
    m = re.fullmatch(r"(uio|in|out)(\d)", pin)
    assert m, f"unknown pin {pin!r}"
    base = {"uio": 0, "in": 11, "out": 19}[m.group(1)]
    return base + int(m.group(2))


def cli():
    exe = os.environ.get("SIGROK_CLI") or shutil.which("sigrok-cli")
    assert exe, ("REFLEX_SIGROK is set but sigrok-cli was not found: install it "
                 "(apt install sigrok-cli) or set SIGROK_CLI")
    return exe


def _spec(name, pins, options):
    parts = [name]
    parts += [f"{k}={channel(v)}" for k, v in (pins or {}).items()]
    parts += [f"{k}={v}" for k, v in (options or {}).items()]
    return ":".join(parts)


def decode(capture, samplerate, decoder, pins, ann, options=None, stack=(),
           tag="capture"):
    """Run sigrok-cli on a capture (bytes, 4 a sample). decoder is the bottom
    decoder; stack is a list of (name, options) placed on top of it; ann is
    the annotation filter for -A, e.g. "uart=rx-data". Returns the list of
    annotation texts, in time order, and the path of the capture file."""
    OUT_DIR.mkdir(exist_ok=True)
    path = OUT_DIR / f"{tag}.bin"
    path.write_bytes(capture)
    chain = [_spec(decoder, pins, options)]
    chain += [_spec(n, None, o) for n, o in stack]
    cmd = [cli(), "-I", f"binary:numchannels=32:samplerate={int(samplerate)}",
           "-i", str(path), "-P", ",".join(chain), "-A", ann]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, f"sigrok-cli failed: {' '.join(cmd)}\n{r.stderr}"
    texts = []
    for line in r.stdout.splitlines():
        m = re.match(r"[\w-]+-\d+: (.*)$", line)
        if m:
            texts.append(m.group(1))
    return texts, path, " ".join(cmd)
