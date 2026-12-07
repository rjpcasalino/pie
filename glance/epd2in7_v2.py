#!/usr/bin/env python3
"""Minimal Waveshare 2.7" e-Paper HAT V2 (264x176) driver using spidev + libgpiod v2 (Linux 6.x / NixOS)."""
import time

EPD_WIDTH = 176
EPD_HEIGHT = 264

# Standard Waveshare 2.7" HAT BCM GPIO pins (Rev 2.1+ requires PWR_PIN = 18 HIGH)
PIN_CS = 8
PIN_RST = 17
PIN_PWR = 18
PIN_DC = 25
PIN_BUSY = 24


class EPD2in7V2:
    def __init__(self, spi_bus=0, spi_dev=0, gpio_chip="/dev/gpiochip0"):
        import spidev
        import gpiod
        from gpiod.line import Direction, Value

        self.width = EPD_WIDTH
        self.height = EPD_HEIGHT
        self._Value = Value

        self.spi = spidev.SpiDev()
        self.spi.open(spi_bus, spi_dev)
        self.spi.max_speed_hz = 4000000
        self.spi.mode = 0b00
        try:
            self.spi.no_cs = True
        except Exception:
            pass

        self.req = gpiod.request_lines(
            gpio_chip,
            consumer="epd2in7v2",
            config={
                PIN_CS: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE),
                PIN_RST: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE),
                PIN_PWR: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE),
                PIN_DC: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.INACTIVE),
                PIN_BUSY: gpiod.LineSettings(direction=Direction.INPUT),
            },
        )

    def _set(self, pin, val):
        self.req.set_value(pin, self._Value.ACTIVE if val else self._Value.INACTIVE)

    def _reset(self):
        self._set(PIN_RST, 1)
        time.sleep(0.02)
        self._set(PIN_RST, 0)
        time.sleep(0.002)
        self._set(PIN_RST, 1)
        time.sleep(0.02)

    def _cmd(self, cmd):
        self._set(PIN_DC, 0)
        self._set(PIN_CS, 0)
        self.spi.writebytes([cmd])
        self._set(PIN_CS, 1)

    def _data(self, data):
        self._set(PIN_DC, 1)
        self._set(PIN_CS, 0)
        if isinstance(data, int):
            self.spi.writebytes([data])
        else:
            for i in range(0, len(data), 4096):
                self.spi.writebytes(data[i:i + 4096])
        self._set(PIN_CS, 1)

    def _wait_busy(self, timeout=10.0):
        t0 = time.monotonic()
        while self.req.get_value(PIN_BUSY) == self._Value.ACTIVE:
            if time.monotonic() - t0 > timeout:
                break
            time.sleep(0.01)

    def init(self):
        self._reset()
        self._wait_busy()
        self._cmd(0x12)  # SWRESET
        self._wait_busy()

        self._cmd(0x01)  # Driver output control (264 = 0x0107)
        self._data([0x07, 0x01, 0x00])

        self._cmd(0x11)  # Data entry mode: X inc, Y inc
        self._data(0x03)

        self._cmd(0x44)  # Set RAM X address start/end (176/8 - 1 = 21 = 0x15)
        self._data([0x00, 0x15])

        self._cmd(0x45)  # Set RAM Y address start/end (0..263 = 0x0107)
        self._data([0x00, 0x00, 0x07, 0x01])

        self._cmd(0x3C)  # BorderWavefrom
        self._data(0x05)

        self._cmd(0x18)  # Read built-in temperature sensor
        self._data(0x80)

        self._cmd(0x4E)  # Set RAM X address counter
        self._data(0x00)
        self._cmd(0x4F)  # Set RAM Y address counter
        self._data([0x00, 0x00])
        self._wait_busy()

    def getbuffer(self, image):
        img = image.convert("1")
        if img.size == (self.height, self.width):
            img = img.rotate(90, expand=True)
        elif img.size != (self.width, self.height):
            img = img.resize((self.width, self.height))
        return bytearray(img.tobytes("raw"))

    def display(self, buf):
        self._cmd(0x4E)
        self._data(0x00)
        self._cmd(0x4F)
        self._data([0x00, 0x00])
        self._cmd(0x24)  # Write RAM (B/W)
        self._data(buf)
        self._cmd(0x22)  # Display Update Control 2 (full refresh)
        self._data(0xF7)
        self._cmd(0x20)  # Activate Display Update Sequence
        self._wait_busy()

    def sleep(self):
        self._cmd(0x10)  # Deep sleep
        self._data(0x01)
        time.sleep(0.05)

    def close(self):
        try:
            self.sleep()
        except Exception:
            pass
        try:
            self.spi.close()
        except Exception:
            pass
        try:
            self.req.release()
        except Exception:
            pass
