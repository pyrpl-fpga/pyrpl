"""Schematic under the settings of the IQ modules (no board needed)."""

from itertools import combinations

import pytest
from qtpy import QtCore, QtGui

from pyrpl import APP

# column of the blocks that are not named after their setting
COLUMN_OF = {
    "mixer_i": "frequency",
    "mixer_q": "frequency",
    "oscillator": "frequency",
    "vco": "vco_input",
    "high_pass": "acbandwidth",
    "low_pass_i": "bandwidth",
    "low_pass_q": "bandwidth",
    "network_analyzer_i": "bandwidth",
    "network_analyzer_q": "bandwidth",
    "gain_i": "gain",
    "gain_q": "gain",
    "modulator_i": "amplitude",
    "modulator_q": "amplitude",
    "sum": "amplitude",
    "output_direct": "output_signal",
}


def process_events():
    for _ in range(5):
        APP.processEvents()


@pytest.fixture
def show(start_simulation):
    """Function that shows the widget of the IQ modules, with the schematic."""
    widgets = []

    def show(profile="default", height=None):
        widget = start_simulation(profile, trigger_channels=True).iqs._create_widget()
        widgets.append(widget)
        widget.show()
        widget.button_schematic.click()
        process_events()
        widget.resize(widget.sizeHint().width(), height or widget.minimumSizeHint().height())
        process_events()
        return widget

    yield show
    for widget in widgets:
        widget.close()
        widget.deleteLater()
    APP.processEvents()


def segments(schematic):
    """(start, stop) of the straight parts of each wire."""
    wires, _ = schematic.wires(schematic.blocks())
    return [list(zip(points, points[1:])) for points in wires]


def as_rect(start, stop):
    (x1, y1), (x2, y2) = start, stop
    return QtCore.QRectF(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))


@pytest.mark.parametrize("profile", ["default", "cordic_vco"])
@pytest.mark.parametrize("height", [None, 1200])
def test_nothing_overlaps(show, profile, height):
    schematic = show(profile, height).schematic
    rects = {name: block.rect for name, block in schematic.blocks().items()}
    assert ("vco" in rects) == (profile == "cordic_vco")
    labels = schematic.labels(schematic.blocks())
    rects.update((f"{text} {index}", rect) for index, (rect, text) in enumerate(labels))
    for (name, rect), (other, other_rect) in combinations(rects.items(), 2):
        assert not rect.intersects(other_rect), (name, other)
    drawing = QtCore.QRectF(schematic.rect())
    for name, rect in rects.items():
        assert drawing.contains(rect), name


@pytest.mark.parametrize("profile", ["default", "cordic_vco"])
def test_blocks_are_in_the_columns_of_their_settings(show, profile):
    widget = show(profile)
    schematic = widget.schematic
    columns = schematic.columns()
    settings = widget.module_widgets[0].attribute_widgets
    for name, (left, right) in columns.items():
        x = settings[name].mapTo(widget, QtCore.QPoint(0, 0)).x() - schematic.x()
        assert left <= x < x + settings[name].width() <= right + 1, name
    for name, block in schematic.blocks().items():
        left, right = columns[COLUMN_OF.get(name, name)]
        assert left <= block.rect.left() and block.rect.right() <= right, name


@pytest.mark.parametrize("profile", ["default", "cordic_vco"])
def test_wires(show, profile):
    """The wires are straight, do not cross and avoid the blocks and texts."""
    schematic = show(profile).schematic
    blocks = schematic.blocks()
    wires = segments(schematic)
    for parts in wires:
        for (x1, y1), (x2, y2) in parts:
            assert abs(x1 - x2) < 1e-6 or abs(y1 - y2) < 1e-6
    obstacles = [(name, block.rect.adjusted(1, 1, -1, -1)) for name, block in blocks.items()]
    obstacles += [(text, rect) for rect, text in schematic.labels(blocks)]
    for parts in wires:
        for part in parts:
            # 1 px wide, since QRectF.intersects ignores empty rectangles
            line = as_rect(*part).adjusted(-0.5, -0.5, 0.5, 0.5)
            for name, rect in obstacles:
                assert not line.intersects(rect), (part, name)
    _, splits = schematic.wires(blocks)
    for wire, other in combinations(wires, 2):
        for part in wire:
            for other_part in other:
                common = as_rect(*part).adjusted(-0.5, -0.5, 0.5, 0.5) & as_rect(
                    *other_part
                ).adjusted(-0.5, -0.5, 0.5, 0.5)
                if not common.isEmpty():
                    center = common.center()
                    assert any(abs(center.x() - x) + abs(center.y() - y) < 1 for x, y in splits), (
                        part,
                        other_part,
                    )


def test_the_columns_follow_the_settings(show):
    """The state of the trigger can widen a column and shift the next ones."""
    widget = show()
    before = widget.schematic.columns()["gain"]
    widget.module.parent.rp.trig.iq0.source = "trig_level"
    widget.module_widgets[0].trigger_label.setMinimumWidth(300)
    process_events()
    gain = widget.schematic.columns()["gain"]
    assert gain[0] > before[0] + 50
    image = widget.grab().toImage()
    # the shading of a column stops at its edges
    ratio = image.devicePixelRatio()
    y = int((widget.schematic.y() + 2) * ratio)
    left, right = widget.schematic.columns()["amplitude"]
    x = widget.schematic.x()
    inside = image.pixelColor(int((x + left + 4) * ratio), y)
    outside = image.pixelColor(int((x + left - 4) * ratio), y)
    assert inside != outside


def luminance(color):
    def linear(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(c / 255) for c in color.getRgb()[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize(
    "window, base, text",
    [("#f0f0f0", "#ffffff", "#000000"), ("#1e1e1e", "#2d2d2d", "#ffffff")],
    ids=["light", "dark"],
)
def test_contrast(show, window, base, text):
    """Texts and wires are readable whatever the theme."""
    schematic = show().schematic
    palette = QtGui.QPalette()
    palette.setColor(QtGui.QPalette.Window, QtGui.QColor(window))
    palette.setColor(QtGui.QPalette.Base, QtGui.QColor(base))
    palette.setColor(QtGui.QPalette.WindowText, QtGui.QColor(text))
    palette.setColor(QtGui.QPalette.Highlight, QtGui.QColor("#0078d7"))
    schematic.setPalette(palette)
    colors = schematic.colors()

    def contrast(*names):
        dark, bright = sorted(luminance(colors[name]) for name in names)
        return (bright + 0.05) / (dark + 0.05)

    for background in ("window", "column", "signal", "setting"):
        assert contrast("text", background) >= 7, background
    for background in ("window", "column", "setting"):
        assert contrast("wire", background) >= 4.5, background
    # the colours are used: the oscillator is filled with that of the settings
    image = schematic.grab().toImage()
    ratio = image.devicePixelRatio()
    corner = schematic.blocks()["oscillator"].rect.topLeft()
    pixel = image.pixelColor(int((corner.x() + 5) * ratio), int((corner.y() + 5) * ratio))
    assert pixel.name() == base


def test_button(show):
    widget = show()
    assert widget.schematic.isVisible()
    widget.button_schematic.click()
    assert not widget.schematic.isVisible()
    widget.button_schematic.click()
    assert widget.schematic.isVisible()
