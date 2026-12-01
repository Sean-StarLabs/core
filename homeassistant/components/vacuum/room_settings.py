"""Types for settings attached to vacuum segments."""

from typing import Literal, NotRequired, TypedDict

type RoomSettingValue = str | int
type RoomSettingScope = Literal["saved", "runtime"]


class RoomSettingOption(TypedDict):
    """A selectable value and its display label."""

    value: RoomSettingValue
    label: str
    translation_key: NotRequired[str]


class RoomSetting(TypedDict):
    """Current value and accepted input for a room setting.

    Options define the complete set of accepted values and do not use bounds.
    Without options, writable settings accept integers, with optional bounds.
    A string without options is display-only.
    """

    value: RoomSettingValue | None
    writable: bool
    options: NotRequired[list[RoomSettingOption]]
    minimum: NotRequired[int]
    maximum: NotRequired[int]
    unit: NotRequired[str]


class RoomSettings(TypedDict):
    """Settings for one segment with an opaque optimistic write revision."""

    name: str
    revision: str
    settings: dict[str, RoomSetting]
