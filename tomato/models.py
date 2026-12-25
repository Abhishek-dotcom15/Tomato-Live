"""The HTTP boundary rejects unknown keys and coerced boolean/number values."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True)


class Point(Input):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class Seed(Input):
    riders: int = Field(ge=0, le=500)
    restaurants: int = Field(ge=0, le=500)
    customers: int = Field(ge=0, le=500)
    near: Point
    rider_capacity: int = Field(default=2, ge=1, le=10)


class Actor(BaseModel):
    id: str
    token: str


class Rider(Actor):
    capacity: int


class Actors(BaseModel):
    riders: list[Rider]
    restaurants: list[Actor]
    customers: list[Actor]


class Item(Input):
    sku: Literal["meal", "drink", "side"]
    quantity: int = Field(ge=1, le=100)


class Create(Input):
    restaurant_id: str = Field(min_length=1, max_length=128)
    items: list[Item] = Field(default_factory=lambda: [Item(sku="meal", quantity=1)], min_length=1, max_length=50)
    dropoff: Point | None = None


class Transition(Input):
    status: Literal["PLACED", "ACCEPTED", "READY", "PICKED_UP", "DELIVERED", "CANCELLED"]


class PaymentData(Input):
    order_id: str = Field(min_length=1, max_length=128)
    amount: PositiveInt


class Payment(Input):
    id: str = Field(min_length=1, max_length=128)
    type: Literal["payment.succeeded"]
    data: PaymentData


class Ask(Input):
    order_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=600)


class Order(BaseModel):
    id: str
    status: str
    total: int
    restaurant_id: str
    paid: bool
    rider_id: str | None
    rider: Point | None
    eta_seconds: int | None
    stale: bool
    last_seen: float | None = None
    route_id: str | None
    stop_no: int | None
    surge: bool
    promised_at: float


class Offer(BaseModel):
    offer_id: str
    order_id: str


class Inbox(BaseModel):
    offers: list[Offer]


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str


class Error(BaseModel):
    error: ErrorDetail
