# Programs the compiler must refuse

Each file here is wrong in one specific way. `compiler/test_c` asserts that
every one is rejected, and with which message. They are the evidence for the
claim that deadlines are checked at compile time.

| File | What is wrong | Check that catches it |
|---|---|---|
| `i2c_target_slow_clock.rfx` | The I2C target, compiled for a 6 MHz clock: the ACK cannot reach SDA within tVD;ACK | deadline, with the path |
| `i2c_od_driven_high.rfx` | Drives open-drain SDA high | open-drain |
| `spi_target_no_gap.rfx` | MISO deadline without stating chip-select setup | deadline (rule fetch) |
| `timer_in_fetch.rfx` | A 60 ns timer started by a rule that changes state | timer vs fetch window |
