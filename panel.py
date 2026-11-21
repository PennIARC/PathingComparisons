"""A collapsible side panel of controls for the visualizer.

The panel is a tree: a Section has a header you click to fold or unfold it,
and holds widgets or further Sections. Labels are functions, so they always
show the current value. Every frame the panel lays itself out from the top,
skipping folded sections, and remembers where each widget landed for clicks.
"""
import pygame

from palette import BUTTON_COLOR, BUTTON_HOVER_COLOR, SLIDER_HANDLE_COLOR, TEXT_COLOR
from text import drawText

ROW_H = 30       # height of one row of controls
GAP = 6          # space between rows and between widgets in a row
INDENT = 12      # extra left margin per level of nesting
HEADER_COLOR = (150, 160, 190)
NOTE_COLOR = (120, 126, 140)      # what a setting does
OPTION_NOTE_COLOR = (170, 176, 190)  # what the selected option does


def _label(value):
    return value() if callable(value) else value


class Widget:
    rect = pygame.Rect(0, 0, 0, 0)

    def layout(self, x, y, width):
        """Places the widget; returns the height it takes."""
        self.rect = pygame.Rect(x, y, width, ROW_H)
        return ROW_H

    def draw(self, surface, font, mouse):
        pass

    def press(self, pos):
        """Mouse went down on the widget. May return something for the caller (e.g. an action to repeat while held)."""
        return None


def _box(surface, rect, hover):
    pygame.draw.rect(surface, BUTTON_HOVER_COLOR if hover else BUTTON_COLOR, rect, 0, 3)
    pygame.draw.rect(surface, BUTTON_HOVER_COLOR, rect, 1, 3)


class Button(Widget):
    """A button. `on_press()` runs on click; whatever it returns is passed back to the caller."""

    def __init__(self, label, on_press):
        self.label, self.on_press = label, on_press

    def draw(self, surface, font, mouse):
        _box(surface, self.rect, self.rect.collidepoint(mouse))
        drawText(surface, TEXT_COLOR, font, self.rect.centerx, self.rect.centery - font.get_height() / 2, _label(self.label), justify="center")

    def press(self, pos):
        return self.on_press()


class Row(Widget):
    """Widgets side by side, sharing the width equally."""

    def __init__(self, *widgets):
        self.widgets = widgets

    def layout(self, x, y, width):
        w = (width - GAP * (len(self.widgets) - 1)) / len(self.widgets)
        for i, widget in enumerate(self.widgets):
            widget.layout(round(x + i * (w + GAP)), y, round(w))
        self.rect = pygame.Rect(x, y, width, ROW_H)
        return ROW_H

    def draw(self, surface, font, mouse):
        for widget in self.widgets:
            widget.draw(surface, font, mouse)

    def press(self, pos):
        for widget in self.widgets:
            if widget.rect.collidepoint(pos):
                return widget.press(pos)
        return None


class Stepper(Widget):
    """"-" and "+" buttons around a readout. `on_step(delta)` gets -1 or +1."""

    def __init__(self, label, on_step, minus="-", plus="+"):
        self.label, self.on_step, self.signs = label, on_step, (minus, plus)

    def layout(self, x, y, width):
        self.rect = pygame.Rect(x, y, width, ROW_H)
        self.minus = pygame.Rect(x, y, ROW_H, ROW_H)
        self.plus = pygame.Rect(x + width - ROW_H, y, ROW_H, ROW_H)
        return ROW_H

    def draw(self, surface, font, mouse):
        for rect, sign in zip((self.minus, self.plus), self.signs):
            _box(surface, rect, rect.collidepoint(mouse))
            drawText(surface, TEXT_COLOR, font, rect.centerx, rect.centery - font.get_height() / 2, sign, justify="center")
        drawText(surface, TEXT_COLOR, font, self.rect.centerx, self.rect.centery - font.get_height() / 2, _label(self.label), justify="center")

    def press(self, pos):
        if self.minus.collidepoint(pos):
            return self.on_step(-1)
        if self.plus.collidepoint(pos):
            return self.on_step(1)
        return None


def Choice(label, options, current, choose):
    """A stepper that moves through `options`, wrapping round at either end; `current()` gives the selected one and `choose(option)` sets it."""
    def step(delta):
        choose(options[(options.index(current()) + delta) % len(options)])
    return Stepper(label, step, "<", ">")


class Slider(Widget):
    """A slider with its label to the right. `apply(value)` runs while dragging."""

    LABEL_W = 120

    def __init__(self, label, value, low, high, step, apply):
        self.label, self.value, self.low, self.high, self.step, self.apply = label, value, low, high, step, apply

    def layout(self, x, y, width):
        self.rect = pygame.Rect(x, y, width, ROW_H)
        self.track = pygame.Rect(x + 6, y, width - self.LABEL_W - 12, ROW_H)
        return ROW_H

    def draw(self, surface, font, mouse):
        cy = self.track.centery
        handle = self.track.left + self.track.width * (self.value - self.low) / (self.high - self.low)
        pygame.draw.line(surface, BUTTON_HOVER_COLOR, (self.track.left, cy), (self.track.right, cy), 2)
        pygame.draw.line(surface, TEXT_COLOR, (self.track.left, cy), (handle, cy), 2)
        pygame.draw.circle(surface, SLIDER_HANDLE_COLOR, (handle, cy), 5)
        drawText(surface, TEXT_COLOR, font, self.track.right + 10, cy - font.get_height() / 2, _label(self.label))

    def press(self, pos):
        if self.track.inflate(10, 0).collidepoint(pos):
            self.drag_to(pos[0])
            return self
        return None

    def drag_to(self, x):
        fraction = max(0.0, min(1.0, (x - self.track.left) / self.track.width))
        value = self.low + round(fraction * (self.high - self.low) / self.step) * self.step
        if value != self.value:
            self.value = value
            self.apply(value)


class Text(Widget):
    """Lines of text, wrapped to the panel width. `lines()` returns a list of strings (or one string)."""

    small = False  # notes use the panel's smaller font

    def __init__(self, lines, color=TEXT_COLOR):
        self.lines, self.color = lines, color

    def layout(self, x, y, width):
        self._wrapped = []
        font = self.font
        lines = self.lines()
        for line in [lines] if isinstance(lines, str) else lines:
            words, current = line.split(" "), ""
            for word in words:
                test = f"{current} {word}".strip()
                if font.size(test)[0] > width and current:
                    self._wrapped.append(current)
                    current = word
                else:
                    current = test
            self._wrapped.append(current)
        height = len(self._wrapped) * (font.get_height() + 2)
        self.rect = pygame.Rect(x, y, width, height)
        return height

    def draw(self, surface, font, mouse):
        font = self.font
        for i, line in enumerate(self._wrapped):
            drawText(surface, self.color, font, self.rect.x, self.rect.y + i * (font.get_height() + 2), line)


class Note(Text):
    """A short description under a control, in the smaller font."""

    small = True

    def __init__(self, lines, color=NOTE_COLOR):
        super().__init__(lines if callable(lines) else (lambda: lines), color)

    def layout(self, x, y, width):
        return super().layout(x, y - GAP + 2, width) - GAP + 2  # sits close under the control it describes


class Section(Widget):
    """A header that folds and unfolds its children. `visible()` can hide the whole section."""

    def __init__(self, title, children, open=True, visible=None):
        self.title, self.children, self.open, self.visible = title, children, open, visible or (lambda: True)

    def layout(self, x, y, width, depth=0):
        self.header = pygame.Rect(x, y, width, ROW_H)
        height = ROW_H + GAP
        self.shown = []
        if self.open:
            for child in self.children:
                if isinstance(child, Section):
                    if not child.visible():
                        continue
                    h = child.layout(x + INDENT, y + height, width - INDENT, depth + 1)
                else:
                    h = child.layout(x + INDENT, y + height, width - INDENT)
                self.shown.append(child)
                height += h + GAP
        self.rect = pygame.Rect(x, y, width, height)
        return height

    def draw(self, surface, font, mouse):
        arrow = "v" if self.open else ">"
        color = TEXT_COLOR if self.header.collidepoint(mouse) else HEADER_COLOR
        drawText(surface, color, font, self.header.x, self.header.centery - font.get_height() / 2, f"{arrow}  {self.title}")
        pygame.draw.line(surface, BUTTON_COLOR, (self.header.x, self.header.bottom - 2), (self.header.right, self.header.bottom - 2))
        for child in self.shown:
            child.draw(surface, font, mouse)

    def press(self, pos):
        if self.header.collidepoint(pos):
            self.open = not self.open
            return None
        for child in self.shown:
            if child.rect.collidepoint(pos):
                return child.press(pos)
        return None


class Panel:
    """The whole panel: a list of top-level Sections drawn down a column at `rect`."""

    def __init__(self, rect, sections, font, small_font):
        self.rect, self.sections, self.font, self.small_font = pygame.Rect(rect), sections, font, small_font
        self.dragging = None  # the Slider being dragged, if any
        self.scroll = 0       # px the content is scrolled up by
        self.height = 0       # px of content at the last draw
        self._give_fonts(sections)

    def _give_fonts(self, widgets):
        for widget in widgets:
            if isinstance(widget, Text):
                widget.font = self.small_font if widget.small else self.font
            for attr in ("children", "widgets"):
                self._give_fonts(getattr(widget, attr, ()))

    def draw(self, surface, mouse):
        pygame.draw.rect(surface, (22, 25, 30), self.rect)
        pygame.draw.line(surface, BUTTON_COLOR, self.rect.topleft, self.rect.bottomleft)
        self.scroll = max(0, min(self.scroll, self.height - self.rect.height))
        top = self.rect.y + GAP * 2 - self.scroll
        y = top
        for section in self.sections:
            if section.visible():
                y += section.layout(self.rect.x + GAP * 2, y, self.rect.width - GAP * 4) + GAP
                section.draw(surface, self.font, mouse)
        self.height = y - top + GAP * 2

    def wheel(self, dy):
        """Scrolls the panel when its content is taller than the window; dy > 0 scrolls up."""
        self.scroll -= dy * ROW_H

    def mouse_down(self, pos):
        """Handles a click; returns what the clicked widget returned (a Slider starts a drag)."""
        for section in self.sections:
            if section.visible() and section.rect.collidepoint(pos):
                result = section.press(pos)
                if isinstance(result, Slider):
                    self.dragging = result
                    return None
                return result
        return None

    def mouse_move(self, pos):
        if self.dragging:
            self.dragging.drag_to(pos[0])

    def mouse_up(self):
        self.dragging = None
