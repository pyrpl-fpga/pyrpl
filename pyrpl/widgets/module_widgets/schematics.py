"""
Schematic of the IQ modules, which IqManagerWidget shows under their settings.

Each block is in the column of the settings that it depends on. The colours are
those of the theme (light or dark), and the sizes follow the font.
"""

from typing import NamedTuple

from qtpy import QtCore, QtGui, QtWidgets

# one setting of each column, from left to right (vco_input: cordic_vco profile)
COLUMNS = (
    "input",
    "acbandwidth",
    "frequency",
    "vco_input",
    "bandwidth",
    "quadrature_factor",
    "gain",
    "amplitude",
    "output_signal",
)

# rows, from top to bottom: "i" and "q" carry the demodulated quadratures
ROWS = ("top", "i", "sin", "center", "cos", "q", "bottom")


def mix(color, other, amount):
    """Color between color (amount = 0) and other (amount = 1)."""
    return QtGui.QColor(
        *(
            round((1 - amount) * a + amount * b)
            for a, b in zip(color.getRgb()[:3], other.getRgb()[:3])
        )
    )


class Block(NamedTuple):
    # "signal" (input or output), "setting", "multiply", "add", "low_pass" or
    # "high_pass"
    kind: str
    rect: QtCore.QRectF
    text: str = ""


class IqSchematic(QtWidgets.QWidget):
    """
    Drawing of the signal path of an IQ module.

    settings are the attribute widgets of an IQ module, by name: the columns of
    the drawing are aligned on them. The drawing and settings must have a common
    parent widget.
    """

    # distance between two rows, in heights of a line of text
    min_pitch = 2.0
    max_pitch = 3.5
    # space above the first row and below the last one, for blocks of two lines
    margins = 3.0

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = {name: settings[name] for name in COLUMNS if name in settings}
        self.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Expanding)
        for widget in self.settings.values():
            widget.installEventFilter(self)

    def eventFilter(self, _widget, event):
        """The drawing follows the settings when they move, e.g. because one of
        them becomes wider."""
        if event.type() in (QtCore.QEvent.Move, QtCore.QEvent.Resize):
            self.parentWidget().update()
        return False

    # geometry

    def _height(self, pitch):
        return int(((len(ROWS) - 1) * pitch + self.margins) * self.fontMetrics().height())

    def minimumSizeHint(self):
        return QtCore.QSize(0, self._height(self.min_pitch))

    def sizeHint(self):
        return QtCore.QSize(0, self._height(2.6))

    def columns(self):
        """Left and right edges of the columns, by name of setting."""
        parent = self.parentWidget()
        origin = self.mapTo(parent, QtCore.QPoint(0, 0)).x()
        left = [
            widget.mapTo(parent, QtCore.QPoint(0, 0)).x() - origin
            for widget in self.settings.values()
        ]
        right = [x + widget.width() for x, widget in zip(left, self.settings.values())]
        edges = [(a + b) / 2 for a, b in zip(right, left[1:])]
        edges = [left[0] - (edges[0] - right[0]), *edges, right[-1] + (left[-1] - edges[-1])]
        return dict(zip(self.settings, zip(edges, edges[1:])))

    def rows(self):
        """Heights of the rows, by name."""
        line = self.fontMetrics().height()
        available = (self.height() / line - self.margins) / (len(ROWS) - 1)
        pitch = min(max(available, self.min_pitch), self.max_pitch) * line
        return {name: self.margins / 2 * line + index * pitch for index, name in enumerate(ROWS)}

    def blocks(self):
        """The blocks, by name."""
        metrics = self.fontMetrics()
        line = metrics.height()
        y = self.rows()
        columns = self.columns()
        x = {name: (left + right) / 2 for name, (left, right) in columns.items()}

        def box(kind, x_center, y_center, text):
            lines = text.split("\n")
            width = max(metrics.boundingRect(part).width() for part in lines) + line
            height = (len(lines) + 0.4) * line
            rect = QtCore.QRectF(x_center - width / 2, y_center - height / 2, width, height)
            return Block(kind, rect, text)

        def symbol(kind, x_center, y_center, width=1.3, height=1.3, text=""):
            width, height = width * line, height * line
            rect = QtCore.QRectF(x_center - width / 2, y_center - height / 2, width, height)
            return Block(kind, rect, text)

        blocks = {
            "input": box("signal", x["input"], y["center"], "input"),
            "mixer_i": symbol("multiply", x["frequency"], y["i"]),
            "mixer_q": symbol("multiply", x["frequency"], y["q"]),
            "quadrature_factor": box(
                "setting", x["quadrature_factor"], y["top"], "× quadrature\nfactor"
            ),
            "gain_i": box("setting", x["gain"], y["i"], "× gain"),
            "gain_q": box("setting", x["gain"], y["q"], "× gain"),
            "amplitude": box("setting", x["amplitude"], y["i"], "+ amplitude"),
            "modulator_i": symbol("multiply", x["amplitude"], y["sin"]),
            "modulator_q": symbol("multiply", x["amplitude"], y["cos"]),
            "sum": symbol("add", x["amplitude"], y["center"]),
            "output_direct": box("signal", x["output_signal"], y["center"], "output direct"),
            "output_signal": box("signal", x["output_signal"], y["top"], "output signal"),
        }
        oscillator = box("setting", x["frequency"], y["center"], "oscillator\nfrequency ω\nphase φ")
        oscillator.rect.setTop(y["sin"] - 0.5 * line)
        oscillator.rect.setBottom(y["cos"] + 0.5 * line)
        blocks["oscillator"] = oscillator
        # the wire to the mixers starts on the right of this one and of its caption
        text = "ac bandwidth"
        margin = metrics.boundingRect(text).width() / 2 + 0.4 * line
        blocks["high_pass"] = symbol(
            "high_pass", columns["acbandwidth"][0] + margin, y["center"], 2.2, 1.5, text
        )
        left, right = columns["bandwidth"]
        for quadrature, row in (("i", "top"), ("q", "bottom")):
            blocks[f"low_pass_{quadrature}"] = symbol(
                "low_pass", left + 0.25 * (right - left), y[quadrature], 2.2, 1.5, "bandwidth"
            )
            # on two lines: with a wide font, one line would reach the caption
            # of the low-pass filter
            analyzer = box("signal", 0, y[row], "network\nanalyzer")
            analyzer.rect.moveRight(right - 0.5 * line)
            blocks[f"network_analyzer_{quadrature}"] = analyzer
        if "vco_input" in x:
            blocks["vco"] = box("setting", x["vco_input"], y["center"], "vco input\n× vco range")
        return blocks

    def wires(self, blocks):
        """
        The wires, as lists of points (the signal goes from the first one to the
        last one), and the points where a signal is split.
        """
        y = self.rows()

        def left(name, height=None):
            rect = blocks[name].rect
            return (rect.left(), rect.center().y() if height is None else height)

        def right(name, height=None):
            rect = blocks[name].rect
            return (rect.right(), rect.center().y() if height is None else height)

        def top(name):
            return (blocks[name].rect.center().x(), blocks[name].rect.top())

        def bottom(name):
            return (blocks[name].rect.center().x(), blocks[name].rect.bottom())

        metrics = self.fontMetrics()
        caption = metrics.boundingRect(blocks["high_pass"].text).width()
        split = blocks["high_pass"].rect.center().x() + caption / 2 + 0.6 * metrics.height()
        split = (split, y["center"])
        analyzer = blocks["network_analyzer_i"].rect.center().x()
        factor = blocks["quadrature_factor"].rect.center().x()
        wires = [
            [right("input"), left("high_pass")],
            [right("high_pass"), split, (split[0], y["i"]), left("mixer_i")],
            [split, (split[0], y["q"]), left("mixer_q")],
            [top("oscillator"), bottom("mixer_i")],
            [bottom("oscillator"), top("mixer_q")],
            [right("oscillator", y["sin"]), left("modulator_i")],
            [right("oscillator", y["cos"]), left("modulator_q")],
            [right("mixer_i"), left("low_pass_i")],
            [right("mixer_q"), left("low_pass_q")],
            [right("low_pass_i"), left("gain_i")],
            [right("low_pass_q"), left("gain_q")],
            [(analyzer, y["i"]), bottom("network_analyzer_i")],
            [(analyzer, y["q"]), top("network_analyzer_q")],
            [(factor, y["i"]), bottom("quadrature_factor")],
            [right("quadrature_factor"), left("output_signal")],
            [right("gain_i"), left("amplitude")],
            [bottom("amplitude"), top("modulator_i")],
            [right("gain_q"), (top("modulator_q")[0], y["q"]), bottom("modulator_q")],
            [bottom("modulator_i"), top("sum")],
            [top("modulator_q"), bottom("sum")],
            [right("sum"), left("output_direct")],
            [top("output_direct"), bottom("output_signal")],
        ]
        if "vco" in blocks:
            wires.append([left("vco"), right("oscillator")])
        splits = [split, (analyzer, y["i"]), (analyzer, y["q"]), (factor, y["i"])]
        return wires, splits

    def labels(self, blocks):
        """The texts outside of the blocks, as (rectangle, text)."""
        metrics = self.fontMetrics()
        line = metrics.height()
        y = self.rows()

        def label(x, y_center, text, align=0):
            """align: part of the text on the left of x (0, 0.5 or 1)"""
            width = metrics.boundingRect(text).width() + 4
            return (QtCore.QRectF(x - align * width, y_center - line / 2, width, line), text)

        def caption(name, side):
            center = blocks[name].rect.center()
            return label(center.x(), center.y() + 1.3 * side * line, blocks[name].text, 0.5)

        oscillator = blocks["oscillator"].rect
        beside = oscillator.center().x() - 0.75 * line
        gain = blocks["gain_i"].rect
        return [
            caption("high_pass", 1),
            caption("low_pass_i", -1),
            caption("low_pass_q", 1),
            label(beside, (y["i"] + oscillator.top()) / 2, "sin(ωt + φ)", 1),
            label(beside, (y["q"] + oscillator.bottom()) / 2, "cos(ωt + φ)", 1),
            label(oscillator.right() + 0.3 * line, y["sin"] - 0.6 * line, "sin(ωt)"),
            label(oscillator.right() + 0.3 * line, y["cos"] + 0.6 * line, "cos(ωt)"),
            label(gain.left() - 0.8 * line, y["i"] - 0.6 * line, "I", 1),
            label(gain.left() - 0.8 * line, y["q"] - 0.6 * line, "Q", 1),
            label(gain.center().x(), y["top"] - 0.6 * line, "quadrature", 0.5),
        ]

    # drawing

    def paint_columns(self, painter, height):
        """Shades every other column over height, in the coordinates of the
        drawing."""
        color = self.colors()["column"]
        for left, right in list(self.columns().values())[::2]:
            painter.fillRect(QtCore.QRectF(left, 0, right - left, height), color)

    def colors(self):
        """Colours from the theme: those of the text, wires, shaded columns, and
        those that fill the blocks."""
        palette = self.palette()
        window = palette.color(QtGui.QPalette.Window)
        text = palette.color(QtGui.QPalette.WindowText)
        return {
            "window": window,
            "text": text,
            "wire": mix(window, text, 0.7),
            "column": mix(window, text, 0.06),
            "signal": mix(window, palette.color(QtGui.QPalette.Highlight), 0.35),
            "setting": palette.color(QtGui.QPalette.Base),
        }

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        colors = self.colors()
        text, wire = colors["text"], colors["wire"]
        blocks = self.blocks()
        wires, splits = self.wires(blocks)

        painter.setBrush(wire)
        for points in wires:
            self._paint_wire(painter, [QtCore.QPointF(*point) for point in points], wire)
        painter.setPen(QtCore.Qt.NoPen)
        for point in splits:
            painter.drawEllipse(QtCore.QPointF(*point), 3.5, 3.5)

        for block in blocks.values():
            painter.setPen(QtGui.QPen(wire, 1.2))
            painter.setBrush(colors["signal" if block.kind == "signal" else "setting"])
            if block.kind in ("signal", "setting"):
                radius = block.rect.height() / 2 if block.kind == "signal" else 3
                painter.drawRoundedRect(block.rect, radius, radius)
                painter.setPen(text)
                painter.drawText(block.rect, QtCore.Qt.AlignCenter, block.text)
            else:
                self._paint_symbol(painter, block, text)
        painter.setPen(text)
        for rect, label in self.labels(blocks):
            painter.drawText(rect, QtCore.Qt.AlignCenter, label)
        painter.end()

    def _paint_wire(self, painter, points, color):
        size = 0.55 * self.fontMetrics().height()  # length of the arrow
        end = points[-1]
        back = points[-2] - end
        length = max(abs(back.x()), abs(back.y()), 1)
        back = QtCore.QPointF(back.x() / length, back.y() / length)  # wires are not oblique
        side = QtCore.QPointF(back.y(), back.x()) * (0.45 * size)
        base = end + back * size
        painter.setPen(QtGui.QPen(color, 1.8))
        painter.drawPolyline(QtGui.QPolygonF([*points[:-1], base]))
        painter.setPen(QtCore.Qt.NoPen)
        painter.drawPolygon(QtGui.QPolygonF([end, base + side, base - side]))

    @staticmethod
    def _paint_symbol(painter, block, color):
        rect = block.rect

        def lines(*points):
            """Polyline through points given as fractions of the block."""
            painter.drawPolyline(
                QtGui.QPolygonF(
                    [
                        QtCore.QPointF(
                            rect.left() + x * rect.width(), rect.top() + y * rect.height()
                        )
                        for x, y in points
                    ]
                )
            )

        if block.kind in ("multiply", "add"):
            painter.drawEllipse(rect)
        else:
            painter.drawRoundedRect(rect, 3, 3)
        painter.setPen(QtGui.QPen(color, 1.8))
        if block.kind == "multiply":
            lines((0.3, 0.3), (0.7, 0.7))
            lines((0.3, 0.7), (0.7, 0.3))
        elif block.kind == "add":
            lines((0.5, 0.22), (0.5, 0.78))
            lines((0.22, 0.5), (0.78, 0.5))
        elif block.kind == "low_pass":
            lines((0.15, 0.3), (0.55, 0.3), (0.85, 0.75))
        elif block.kind == "high_pass":
            lines((0.15, 0.75), (0.45, 0.3), (0.85, 0.3))
