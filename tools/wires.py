"""The wires of the photo: their paths over the picture, and the signal of a capture drawn along them as light.

The groups follow the settings of the class models: SCI_B on GPIO18 and GPIO19 (red and blue), SPI_A on GPIO58 to 61
(black, white, green, brown), CAN on the header with the printed names CANH (red) and CANL (yellow). The long white
wire is ground and stays dark.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import cache
from pathlib import Path

import numpy as np
from okna import Image
from PIL import ImageFilter

from buslock.wave import Capture

PHOTO = Path(__file__).resolve().parents[1] / "coursework" / "photos" / "stanowisko.jpg"

PATHS: dict[str, Sequence[tuple[int, int]]] = {
    "red": [
        (90, 640), (62, 628), (72, 616), (100, 620), (125, 660), (165, 745), (215, 865), (255, 985), (290, 1075),
        (322, 1155), (350, 1215), (400, 1285), (480, 1325), (560, 1345), (640, 1357), (700, 1370), (760, 1385),
        (810, 1392), (860, 1388), (900, 1375), (950, 1352), (1000, 1333), (1050, 1313), (1100, 1290), (1150, 1270),
        (1180, 1255), (1205, 1230), (1219, 1200), (1213, 1175), (1195, 1140), (1165, 1105), (1120, 1060),
        (1080, 1025), (1045, 985), (1025, 950), (1012, 900), (1005, 850), (1010, 815), (1020, 795),
    ],
    "blue": [
        (75, 607), (110, 615), (140, 655), (180, 745), (230, 865), (270, 975), (305, 1075), (330, 1150), (356, 1215),
        (404, 1285), (480, 1328), (560, 1348), (640, 1360), (700, 1375), (800, 1398), (850, 1397), (900, 1385),
        (950, 1365), (1000, 1347), (1050, 1328), (1100, 1305), (1150, 1285), (1180, 1263), (1207, 1230),
        (1207, 1190), (1190, 1155), (1150, 1105), (1100, 1055), (1055, 1010), (1025, 965), (1010, 910), (1008, 870),
        (1013, 840), (1022, 826),
    ],
    "black": [
        (72, 697), (60, 715), (65, 745), (85, 785), (110, 835), (140, 900), (175, 965), (210, 1040), (250, 1115),
        (300, 1185), (350, 1240), (400, 1288), (480, 1330), (560, 1350), (640, 1362), (760, 1390), (850, 1405),
        (900, 1397), (950, 1380), (1000, 1362), (1050, 1342), (1100, 1320), (1150, 1290), (1180, 1265),
        (1204, 1225), (1195, 1185), (1170, 1145), (1130, 1100), (1090, 1060), (1050, 1020), (1020, 1005), (995, 990),
        (970, 960), (962, 930), (970, 900), (990, 886),
    ],
    "white": [
        (570, 575), (545, 578), (510, 605), (470, 655), (430, 710), (395, 780), (365, 860), (340, 930), (334, 980),
        (325, 1040), (322, 1110), (335, 1170), (360, 1220), (400, 1275), (450, 1310), (560, 1347), (650, 1365),
        (750, 1387), (800, 1402), (850, 1408), (900, 1403), (950, 1393), (1000, 1378), (1050, 1357), (1100, 1330),
        (1150, 1298), (1180, 1270), (1205, 1245), (1235, 1205), (1250, 1165), (1258, 1120), (1266, 1080),
        (1285, 1040), (1295, 990), (1315, 940), (1345, 875), (1380, 825), (1430, 790), (1490, 772),
    ],
    "green": [
        (578, 668), (560, 650), (530, 655), (480, 670), (420, 695), (380, 735), (345, 790), (325, 850), (318, 910),
        (317, 990), (318, 1080), (328, 1150), (350, 1215), (385, 1265), (420, 1297), (500, 1335), (600, 1356),
        (700, 1380), (800, 1407), (850, 1413), (900, 1410), (950, 1400), (1000, 1385), (1050, 1367), (1100, 1343),
        (1150, 1312), (1180, 1285), (1210, 1255), (1240, 1210), (1255, 1160), (1262, 1100), (1264, 1050),
        (1268, 1000), (1280, 950), (1305, 905), (1345, 872), (1400, 855), (1450, 852), (1485, 858), (1500, 865),
    ],
    "brown": [
        (578, 710), (570, 685), (550, 670), (510, 670), (460, 680), (410, 700), (370, 740), (340, 800), (328, 860),
        (325, 930), (326, 1010), (330, 1090), (345, 1160), (370, 1215), (400, 1260), (450, 1305), (500, 1335),
        (600, 1365), (700, 1390), (800, 1420), (850, 1428), (900, 1422), (950, 1410), (1000, 1397), (1050, 1380),
        (1100, 1355), (1150, 1323), (1190, 1293), (1225, 1250), (1250, 1210), (1265, 1160), (1270, 1100),
        (1273, 1040), (1280, 980), (1300, 935), (1335, 895), (1380, 875), (1430, 868), (1470, 880), (1505, 905),
    ],
    "yellow": [
        (152, 1605), (155, 1570), (175, 1535), (210, 1512), (260, 1500), (330, 1507), (400, 1520), (470, 1540),
        (540, 1570), (600, 1605), (645, 1650), (690, 1705), (740, 1765), (800, 1810), (840, 1822), (862, 1812),
        (872, 1790), (865, 1755), (850, 1710), (835, 1660), (820, 1610), (812, 1570), (815, 1520), (830, 1485),
        (860, 1455), (900, 1432), (950, 1418), (1000, 1405), (1050, 1387), (1100, 1352), (1150, 1320), (1200, 1297),
        (1240, 1292), (1280, 1302), (1310, 1330), (1330, 1380), (1340, 1440), (1342, 1500), (1345, 1570),
        (1360, 1620), (1385, 1670), (1415, 1730), (1450, 1775), (1455, 1800),
    ],
    "crimson": [
        (200, 1627), (175, 1600), (170, 1575), (200, 1545), (240, 1515), (290, 1500), (340, 1498), (400, 1508),
        (470, 1528), (540, 1560), (600, 1597), (650, 1655), (700, 1725), (750, 1790), (800, 1830), (840, 1838),
        (852, 1815), (848, 1765), (830, 1700), (812, 1640), (803, 1590), (805, 1545), (815, 1505), (840, 1472),
        (880, 1448), (940, 1430), (1000, 1420), (1050, 1400), (1100, 1372), (1150, 1335), (1200, 1312),
        (1240, 1305), (1280, 1312), (1320, 1345), (1345, 1385), (1355, 1440), (1360, 1520), (1365, 1570),
        (1380, 1620), (1415, 1695), (1450, 1750), (1485, 1795),
    ],
}  # fmt: skip

UART_LIGHT, WHITE_LIGHT = (90, 255, 150), (255, 255, 255)
CANH_LIGHT, CANL_LIGHT = (255, 120, 100), (255, 225, 90)
"""Which wires carry a channel, in which light, and whether the light means a high or a low voltage: on lines that rest
high the light is on while they are pulled low."""
ROUTES = {
    "LOCK": [("red", UART_LIGHT, False), ("blue", UART_LIGHT, False)],
    "BRIDGE": [("red", (110, 215, 255), False), ("blue", (110, 215, 255), False)],
    "CS": [("white", (255, 157, 181), False)],
    "CLK": [("black", (255, 205, 90), True)],
    "SIMO": [("green", (110, 215, 255), True)],
    "SOMI": [("brown", UART_LIGHT, True)],
    "CANH": [("crimson", CANH_LIGHT, True)],
    "CANL": [("yellow", CANL_LIGHT, False)],
}
THRESHOLDS = {"CANH": 3.0, "CANL": 2.0}


@cache
def curve(name: str, step: float = 3.0) -> np.ndarray:
    """Points about ``step`` photo pixels apart on a Catmull-Rom curve through the marked points."""
    p = np.asarray(PATHS[name], float)
    p = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    t = np.linspace(0, 1, 40, endpoint=False)[:, None]
    parts = [
        0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t**2 + (3 * b - a - 3 * c + d) * t**3)
        for a, b, c, d in zip(p[:-3], p[1:-2], p[2:-1], p[3:], strict=True)
    ]
    points = np.vstack(parts)
    way = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(points, axis=0).T))])
    even = np.arange(0, way[-1], step)
    return np.column_stack([np.interp(even, way, points[:, i]) for i in range(2)])


@cache
def _photo(crop: tuple[int, int, int, int], size: tuple[int, int]) -> Image.Image:
    return Image.open(PHOTO).convert("RGB").resize(size, Image.LANCZOS, box=crop)


def _levels(capture: Capture, channel: str, now: float, span: float, count: int, to_lock: bool) -> np.ndarray:
    """1 where the light is on: the end of the wire near the sender shows ``now``, the other end ``span`` earlier."""
    delay = np.linspace(0, span, count)
    if not to_lock:
        delay = delay[::-1]
    at = ((now - delay) * capture.rate).astype(int)
    inside = (at >= 0) & (at < capture.samples)
    volts = capture[channel][np.clip(at, 0, capture.samples - 1)]
    high = volts > THRESHOLDS.get(channel, 1.65)
    return np.where(inside, high, channel in ("LOCK", "BRIDGE", "CANL", "CS"))


def lit(
    crop: tuple[int, int, int, int], size: tuple[int, int], capture: Capture | None, now: float = 0.0,
    span: float = 1.0, senders: Sequence[str] = (),
) -> Image.Image:  # fmt: skip
    """The photo cut to ``crop`` and scaled to ``size`` with the last ``span`` seconds of a capture on its wires."""
    picture = _photo(crop, size)
    if capture is None:
        return picture
    k = size[0] / (crop[2] - crop[0])
    core = np.zeros((size[1], size[0], 3), np.float32)
    yy, xx = np.mgrid[-4:5, -4:5]
    dot = np.clip(1.15 * max(2.0, 5.4 * k) - np.hypot(xx, yy), 0, 1)[..., None].astype(np.float32)
    for channel in capture.channels:
        for wire, color, when_high in ROUTES.get(channel, ()):
            points = curve(wire)
            on = _levels(capture, channel, now, span, len(points), channel in senders) == when_high
            spots = np.round((points - crop[:2]) * k).astype(int)
            light = np.asarray(color, np.float32) * dot
            for (x, y), bright in zip(spots, on, strict=True):
                if 4 <= x < size[0] - 4 and 4 <= y < size[1] - 4:
                    part = core[y - 4 : y + 5, x - 4 : x + 5]
                    np.maximum(part, light * (1.0 if bright else 0.16), out=part)
    glow = Image.fromarray(core.astype(np.uint8))
    halo = np.asarray(glow.filter(ImageFilter.GaussianBlur(9 * k + 2)), np.float32)
    base = np.asarray(picture, np.float32) * 0.75
    mixed = base + 1.5 * halo
    strong = core.max(axis=2, keepdims=True) / 255
    mixed = mixed * (1 - 0.85 * strong) + core * 0.85 + 40 * strong**3
    return Image.fromarray(np.clip(mixed, 0, 255).astype(np.uint8))
