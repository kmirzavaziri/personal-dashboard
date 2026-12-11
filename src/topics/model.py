from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from pkg.model.base import Model


class Topic(Model):
    class Item(BaseModel):
        model_config = ConfigDict(extra='forbid')

        title: str
        task: str = ''

    class Group(BaseModel):
        model_config = ConfigDict(extra='forbid')

        name: str = ''
        items: list['Topic.Item']

    SUBDIR: ClassVar[str] = 'topics'

    key: str
    name: str
    order: int = 0
    groups: list[Group]
