"""The settings of a strategy, described so that the page can make a form out of them.

The web API checks what you enter against this description. It never runs the strategy itself, so a
rule that a strategy adds in its own code is checked by the engine a moment later.
"""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.core.forms import WrongValues, read_number
from app.strategies.interface import StrategyParams

type FieldKind = Literal["whole number", "number", "yes or no", "text", "choice"]
# A number with decimals is text, so that no digit gets lost.
type FieldValue = bool | int | str | None
LONGEST_TEXT = 1000


class SettingField(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    label: str
    help: str | None = None
    kind: FieldKind
    # Whether it may stay empty.
    optional: bool = False
    # Without a default you have to fill it in.
    has_default: bool = False
    default: FieldValue = None
    choices: tuple[int | str, ...] = ()
    at_least: str | None = None
    more_than: str | None = None
    at_most: str | None = None
    less_than: str | None = None


class CannotShow(Exception):
    """A setting has a kind that the page has no field for."""


_KINDS: Mapping[str, FieldKind] = {
    "integer": "whole number",
    "number": "number",
    "boolean": "yes or no",
    "string": "text",
}
_LIMITS = {
    "at_least": "minimum",
    "more_than": "exclusiveMinimum",
    "at_most": "maximum",
    "less_than": "exclusiveMaximum",
}


def describe(params: type[StrategyParams]) -> list[SettingField]:
    schema = params.model_json_schema()
    definitions = schema.get("$defs", {})
    required = schema.get("required", [])
    fields = []
    for name, original in schema.get("properties", {}).items():
        found, optional = _simple(name, original, definitions)
        choices = found.get("enum", [found["const"]] if "const" in found else [])
        if not all(type(choice) in (int, str) for choice in choices):
            raise CannotShow(_cannot_show(name))
        kind = "choice" if choices else _KINDS.get(found.get("type", ""))
        if kind is None or "format" in found:
            raise CannotShow(_cannot_show(name))
        default = original.get("default")
        if kind == "number" and default is not None:
            default = str(default)
        fields.append(
            SettingField(
                name=name,
                label=original.get("title") or name,
                help=original.get("description"),
                kind=kind,
                optional=optional,
                has_default=name not in required,
                default=default,
                choices=tuple(choices),
                **{
                    ours: _short(found[theirs])
                    for ours, theirs in _LIMITS.items()
                    if theirs in found
                },
            )
        )
    return fields


def _short(limit: object) -> str:
    """Pydantic turns every limit of a Decimal into a number with a decimal point, such as 50.0."""
    return f"{Decimal(str(limit)).normalize():f}"


def _simple(
    name: str, schema: Mapping[str, Any], definitions: Mapping[str, Any]
) -> tuple[Mapping[str, Any], bool]:
    """The part that says what may be entered, and whether nothing may be entered as well."""
    if "$ref" in schema:
        return _simple(name, definitions[schema["$ref"].rpartition("/")[2]], definitions)
    if "anyOf" not in schema:
        return schema, False
    options = [_simple(name, option, definitions)[0] for option in schema["anyOf"]]
    values = [option for option in options if option.get("type") != "null"]
    optional = len(values) < len(options)
    if [option.get("type") for option in values] == ["number", "string"]:
        # A Decimal, which may be written both ways.
        values = values[:1]
    if len(values) != 1:
        raise CannotShow(_cannot_show(name))
    return values[0], optional


def _cannot_show(name: str) -> str:
    return (
        f'The page has no field for the setting "{name}". Use a number, text, yes or no (bool), '
        "or a choice (Literal)."
    )


def check_values(
    fields: Sequence[SettingField], values: Mapping[str, object]
) -> dict[str, FieldValue]:
    """The settings as they are saved. Raises `WrongValues` with a message for each wrong field."""
    problems = {
        name: "This setting does not exist (any more)."
        for name in values.keys() - {field.name for field in fields}
    }
    checked: dict[str, FieldValue] = {}
    for field in fields:
        value = values.get(field.name, field.default if field.has_default else None)
        try:
            checked[field.name] = _check(field, value)
        except ValueError as error:
            problems[field.name] = str(error)
    if problems:
        raise WrongValues(problems)
    return checked


def _check(field: SettingField, value: object) -> FieldValue:
    if value is None or value == "":
        if field.optional:
            return None
        if field.kind == "text" and value == "" and field.default == "":
            return ""
        raise ValueError("Fill this in.")
    match field.kind:
        case "yes or no":
            if not isinstance(value, bool):
                raise ValueError("Choose yes or no.")
            return value
        case "choice":
            for choice in field.choices:
                if not isinstance(value, bool) and str(choice) == str(value):
                    return choice
            raise ValueError("Choose one of the list.")
        case "text":
            if not isinstance(value, str) or len(value) > LONGEST_TEXT or "\x00" in value:
                raise ValueError(f"Enter text of at most {LONGEST_TEXT} characters.")
            return value
        case "whole number" | "number":
            number = read_number(value)
            _within_limits(field, number)
            if field.kind == "number":
                return f"{number:f}"
            if number != number.to_integral_value():
                raise ValueError("Enter a whole number.")
            return int(number)


def _within_limits(field: SettingField, number: Decimal) -> None:
    if field.at_least is not None and number < Decimal(field.at_least):
        raise ValueError(f"This must be at least {field.at_least}.")
    if field.more_than is not None and number <= Decimal(field.more_than):
        raise ValueError(f"This must be more than {field.more_than}.")
    if field.at_most is not None and number > Decimal(field.at_most):
        raise ValueError(f"This must be at most {field.at_most}.")
    if field.less_than is not None and number >= Decimal(field.less_than):
        raise ValueError(f"This must be less than {field.less_than}.")
