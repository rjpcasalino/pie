"""Minimal gpiod v2 + spidev epdconfig backend for official waveshare_epd.epd2in7_V2 on NixOS/Linux 6.x."""
import time
import spidev
import gpiod
from gpiod.line import Direction, Value

RST_PIN = 17
DC_PIN = 25
CS_PIN = 8
BUSY_PIN = 24
PWR_PIN = 18

_spi = None
_req = None


def digital_write(pin, value):
    if _req is None or pin == CS_PIN:
        return
    _req.set_value(pin, Value.ACTIVE if value else Value.INACTIVE)


def digital_read(pin):
    if _req is None:
        return 0
    return 1 if _req.get_value(pin) == Value.ACTIVE else 0


def delay_ms(delaytime):
    time.sleep(delaytime / 1000.0)


def spi_writebyte(data):
    _spi.writebytes(data)


def spi_writebyte2(data):
    _spi.writebytes2(data)


def module_init():
    global _spi, _req
    if _spi is None:
        _spi = spidev.SpiDev()
        _spi.open(0, 0)
        _spi.max_speed_hz = 4000000
        _spi.mode = 0b00
    if _req is None:
        _req = gpiod.request_lines(
            "/dev/gpiochip0",
            consumer="waveshare-epd",
            config={
                RST_PIN: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE),
                PWR_PIN: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE),
                DC_PIN: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.INACTIVE),
                BUSY_PIN: gpiod.LineSettings(direction=Direction.INPUT),
            },
        )
    return 0


def module_exit(cleanup=False):
    global _spi, _req
    if _spi is not None:
        try:
            _spi.close()
        except Exception:
            pass
        _spi = None
    if _req is not None:
        try:
            _req.set_value(RST_PIN, Value.INACTIVE)
            _req.set_value(DC_PIN, Value.INACTIVE)
            _req.set_value(PWR_PIN, Value.INACTIVE)
            _req.release()
        except Exception:
            pass
        _req = None
