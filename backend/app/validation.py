"""Shared strict schemas: reject coercion and unknown fields at the API boundary."""
from typing import Annotated
from pydantic import BaseModel, ConfigDict, StringConstraints, StrictStr, StrictInt, StrictBool, StrictFloat

class InputModel(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=False, allow_inf_nan=False)

Identifier = Annotated[StrictStr, StringConstraints(min_length=1,max_length=64,pattern=r'^[A-Za-z0-9-]+$')]
UUIDText = Annotated[StrictStr, StringConstraints(pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')]
PageText = Annotated[StrictStr, StringConstraints(max_length=80000)]
