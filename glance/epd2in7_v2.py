#!/usr/bin/env python3
"""Minimal Waveshare 2.7" e-Paper HAT V2 (264x176) driver using spidev + gpiod (Linux 6.x / NixOS)."""
import time

EPD_WIDTH = 176
EPD_HEIGHT = 264

# Standard Waveshare 2.7" HAT BCM GPIO pins
PIN_RST = 17
PIN_DC = 25
PIN_BUSY = 24
PIN_CS = 8


class EPD2in7V2:
    def __init__(self, spi_bus=0, spi_dev=0, gpio_chip="/dev/gpiochip0"):
        import spidev
        import gpiod

        self.width = EPD_WIDTH
        self.height = EPD_HEIGHT

        self.spi = spidev.SpiDev()
        self.spi.open(spi_bus, spi_dev)
        self.spi.max_speed_hz = 4000000
        self.spi.mode = 0b00

        self.chip = gpiod.Chip(gpio_chip)
        self.rst = self.chip.get_line(PIN_RST)
        self.dc = self.chip.get_line(PIN_DC)
        self.busy = self.chip.get_line(PIN_BUSY)

        self.rst.request(consumer="epd2in7v2", type=gpiod.LINE_REQ_DIR_OUT, default_vals=[1])
        self.dc.request(consumer="epd2in7v2", type=gpiod.LINE_REQ_DIR_OUT, default_vals=[0])
        self.busy.request(consumer="epd2in7v2", type=gpiod.LINE_REQ_DIR_IN)

    def _reset(self):
        self.rst.set_value(1)
        time.sleep(0.02)
        self.rst.set_value(0)
        time.sleep(0.002)
        self.rst.set_value(1)
        time.sleep(0.02)

    def _cmd(self, cmd):
        self.dc.set_value(0)
        self.spi.writebytes([cmd])

    def _data(self, data):
        self.dc.set_value(1)
        if isinstance(data, int):
            self.spi.writebytes([data])
        else:
            # Chunk writes to stay under spidev 4096-byte buffer limit
            for i in range(0, len(data), 4096):
                self.spi.writebytes(data[i:i + 4096])

    def _wait_busy(self, timeout=10.0):
        t0 = time.monotonic()
        while self.busy.get_value() == 1:
            if time.monotonic() - t0 > timeout:
                break
            time.sleep(0.01)

    def init(self):
        self._reset()
        self._wait_busy()
        self._cmd(0x12)  # SWRESET
        self._wait_busy()

        self._cmd(0x45)  # RAM Y address start/end
        self._data([0x00, 0x00, 0x07, 0x01])
        self._cmd(0x4F)  # RAM Y address counter
        self._data([0x00, 0x00])
        self._cmd(0x11)  # Data entry mode
        self._data(0x03)

    def getbuffer(self, image):
        # Accept 264x176 landscape PIL Image, rotate 90 deg to 176x264 panel orientation
        img = image.convert("1")
        if img.size == (self.height, self.width):
            img = img.rotate(90, expand=True)
        elif img.size != (self.width, self.height):
            img = img.resize((self.width, self.height))
        buf = bytearray(img.tobytes("raw"))
        return buf

    def display(self, buf):
        self._cmd(0x24)  # Write RAM (B/W)
        self._data(buf)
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
        for ln in (self.rst, self.dc, self.busy):
            try:
                ln.release()
            except Exception:
                pass
