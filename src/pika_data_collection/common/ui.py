"""Shared terminal output for setup prompts."""
from rich.console import Console

console = Console(highlight=False, markup=False)
SIDE = {"left": "左手", "right": "右手", "single": "单台"}


def section(title):
    console.print()
    console.rule(title, align="left", style="bold bright_blue")


def prompt(question):
    console.print(question, style="bold bright_yellow", end="")
    return input()


def confirm(question):
    try:
        return prompt(f"\n{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False
