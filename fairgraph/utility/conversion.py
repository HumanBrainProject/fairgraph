"""
Conversion of plain strings given for IRI, date, datetime and time properties into the corresponding types.
"""

# Copyright 2018-2026 CNRS and fairgraph authors and/or their employers

# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at

#     http://www.apache.org/licenses/LICENSE-2.0

# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from __future__ import annotations
from datetime import date, datetime, time
from typing import Any, TYPE_CHECKING

from openminds import IRI

if TYPE_CHECKING:
    from openminds.properties import Property


TEMPORAL_TYPES = (datetime, date, time)


def convert_string(prop: Property, value: str) -> Any:
    """
    Convert a string given for a property that does not accept strings into the property's type,
    if this does not change how the value is serialized to JSON-LD; otherwise return the string unchanged.

    For an IRI property, any string is converted, since an IRI is serialized as its string.
    For a date, datetime or time property, the string is converted only if it is in the canonical
    ISO 8601 form that the converted value is serialized as, e.g. "2024-01-01" but not "2024-1-1".
    """
    if str in prop.types:
        return value
    if IRI in prop.types:
        return IRI(value)
    for temporal_type in prop.types:
        if temporal_type in TEMPORAL_TYPES:
            try:
                converted = temporal_type.fromisoformat(value)
            except ValueError:
                continue
            # datetime is a subclass of date, so date.fromisoformat() could in principle
            # return a datetime; requiring the exact type keeps the serialization unchanged
            if type(converted) is temporal_type and converted.isoformat() == value:
                return converted
    return value


def convert_property_value(prop: Property, value: Any) -> Any:
    """
    Convert the string value(s) of a property into the property's type, where this is lossless
    (see `convert_string()`). Lists and tuples are converted item by item, keeping their type.
    Other values are returned unchanged.
    """
    if isinstance(value, str):
        return convert_string(prop, value)
    elif isinstance(value, (list, tuple)) and any(isinstance(item, str) for item in value):
        items = [convert_string(prop, item) if isinstance(item, str) else item for item in value]
        return tuple(items) if isinstance(value, tuple) else items
    return value
