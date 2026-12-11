"""Contrôle du design system DSIG (C16)."""

from __future__ import annotations

from typing import Any


def _channel(value: str) -> tuple[float, float, float]:
    color = value.removeprefix("#")
    if len(color) != 6:
        raise ValueError(f"Couleur invalide : {value}")
    red, green, blue = (int(color[i:i + 2], 16) / 255 for i in (0, 2, 4))

    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    return linear(red), linear(green), linear(blue)


def contrast_ratio(foreground: str, background: str) -> float:
    def luminance(color: str) -> float:
        red, green, blue = _channel(color)
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    lighter = max(luminance(foreground), luminance(background))
    darker = min(luminance(foreground), luminance(background))
    return (lighter + 0.05) / (darker + 0.05)


def validate_tokens(tokens: dict[str, Any]) -> list[str]:
    problems = []
    if tokens.get("emoji") is not False:
        problems.append("Les emojis doivent être explicitement désactivés.")
    colors = tokens.get("colors") or {}
    for theme in ("light", "dark"):
        palette = colors.get(theme) or {}
        for name in ("background", "surface", "text", "primary", "muted"):
            if not str(palette.get(name, "")).startswith("#"):
                problems.append(f"{theme}.{name} manquant.")
        if palette.get("text") and palette.get("background"):
            if contrast_ratio(palette["text"], palette["background"]) < 4.5:
                problems.append(f"Contraste texte/{theme} insuffisant.")
        if palette.get("primary") and palette.get("background"):
            if contrast_ratio(palette["primary"], palette["background"]) < 3:
                problems.append(f"Contraste primaire/{theme} insuffisant.")
    return problems
