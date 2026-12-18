#!/usr/bin/env python3
"""Standalone endless Christmas color cycle daemon for FancyLink / Bweetech BLE lights."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import time

from bleak import BleakClient, BleakScanner

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("fancylink-xmas")

SILABS_LIGHT_STATE_UUID = "76e137ac-b15f-49d7-9c4c-e278e6492ad9"

XMAS_PALETTE_XY: list[tuple[str, int, int]] = [
    ("Christmas Red",   44236, 20644),
    ("Emerald Green",   11272, 46202),
    ("Warm Gold",       34078, 28508),
    ("Candy Cane Red",  42598, 19005),
    ("Pine Green",      12124, 44564),
    ("Snow Frost",      18678, 19988),
]


def _fancylink_power(on: bool, ctrl: int = 0x03) -> bytes:
    return bytes([ctrl, 0x06, 0x00, 0x01 if on else 0x00])


def _fancylink_brightness(pct: int, trans: int = 4, ctrl: int = 0x03) -> bytes:
    lvl = max(1, min(254, round(max(1, min(100, pct)) * 254 / 100)))
    return bytes([ctrl, 0x08, 0x00, 0x00, lvl]) + max(0, min(65535, int(trans))).to_bytes(2, "little")


def _fancylink_color_xy(x_u16: int, y_u16: int, trans: int = 10, ctrl: int = 0x03) -> bytes:
    return (
        bytes([ctrl, 0x00, 0x03, 0x07])
        + max(0, min(65279, int(x_u16))).to_bytes(2, "little")
        + max(0, min(65279, int(y_u16))).to_bytes(2, "little")
        + max(0, min(65535, int(trans))).to_bytes(2, "little")
    )


def _make_client(dev, adapter: str, timeout: float = 12.0) -> BleakClient:
    try:
        return BleakClient(dev, timeout=timeout, bluez={"adapter": adapter})
    except TypeError:
        return BleakClient(dev, adapter=adapter, timeout=timeout)


async def run_loop(mac: str, adapter: str, interval: float, transition: int, phase: int) -> None:
    mac = mac.upper()
    stop_ev = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_ev.set)
        except NotImplementedError:
            pass

    steps = 0
    while not stop_ev.is_set():
        client: BleakClient | None = None
        try:
            log.info("Scanning for FancyLink light %s on %s...", mac, adapter)
            try:
                dev = await BleakScanner.find_device_by_address(mac, timeout=8.0, bluez={"adapter": adapter})
            except TypeError:
                dev = await BleakScanner.find_device_by_address(mac, timeout=8.0, adapter=adapter)
            if dev is None:
                log.warning("%s not advertising in BLE range on %s; retrying in 8s", mac, adapter)
                await asyncio.sleep(8.0)
                continue

            await asyncio.sleep(0.4)
            client = _make_client(dev, adapter, timeout=12.0)
            await client.connect()
            await asyncio.sleep(0.35)
            await client.write_gatt_char(SILABS_LIGHT_STATE_UUID, _fancylink_power(True), response=True)
            await asyncio.sleep(0.25)
            await client.write_gatt_char(SILABS_LIGHT_STATE_UUID, _fancylink_brightness(100, trans=4), response=True)
            await asyncio.sleep(0.25)
            log.info("Connected to %s on %s — starting endless Xmas color cycle (interval=%.1fs, phase=%d)", mac, adapter, interval, phase)

            while not stop_ev.is_set() and client.is_connected:
                slot = int(time.time() / interval) + phase
                cname, cx, cy = XMAS_PALETTE_XY[slot % len(XMAS_PALETTE_XY)]
                await client.write_gatt_char(
                    SILABS_LIGHT_STATE_UUID,
                    _fancylink_color_xy(cx, cy, trans=transition),
                    response=True,
                )
                steps += 1
                if steps <= 6 or steps % 24 == 0:
                    log.info("%s step=%d color=%s", mac, steps, cname)
                # Align smoothly to wall-clock ticks so multi-host sticks stay in rhythm
                next_tick = (int(time.time() / interval) + 1) * interval
                wait_s = max(0.5, min(interval + 0.5, next_tick - time.time()))
                try:
                    await asyncio.wait_for(stop_ev.wait(), timeout=wait_s)
                except asyncio.TimeoutError:
                    pass
        except Exception as e:
            log.warning("Error on %s (%s); reconnecting in 5s", mac, repr(e) if not str(e) else str(e))
            await asyncio.sleep(5.0)
        finally:
            if client is not None:
                try:
                    if client.is_connected:
                        await client.disconnect()
                except Exception:
                    pass


def main() -> None:
    p = argparse.ArgumentParser(description="FancyLink BLE endless Christmas color cycle")
    p.add_argument("--mac", required=True, help="FancyLink BLE MAC address")
    p.add_argument("--adapter", default="hci0", help="BlueZ HCI adapter (default: hci0)")
    p.add_argument("--interval", type=float, default=2.5, help="Seconds per color step")
    p.add_argument("--transition", type=int, default=10, help="Transition time in tenths of a second")
    p.add_argument("--phase", type=int, default=1, help="Palette phase offset")
    args = p.parse_args()
    asyncio.run(run_loop(args.mac, args.adapter, args.interval, args.transition, args.phase))


if __name__ == "__main__":
    main()
