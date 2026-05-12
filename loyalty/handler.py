from datetime import datetime, timezone
from decimal import Decimal

from pydantic import BaseModel, Field

from loyalty import data
from loyalty.data import BalanceInfo, BalanceInfo, Purchase, Reward
from loyalty.decorators import get, post
from loyalty.sql_client import DBConnection


class CustomerRequest(BaseModel):
    customer_id: str


class RedeemRequest(BaseModel):
    customer_id: str
    reward_id: str


class RefundRequestPath(BaseModel):
    customer_id: str
    transaction_id: str


class OptionalTimestamp(BaseModel):
    timestamp: datetime = Field(default_factory=lambda: datetime.now(tz=timezone.utc))


class RefundRequestBody(OptionalTimestamp):
    amount: Decimal


@post(pattern="/rewards", body_schema=Reward)
def add_reward(conn: DBConnection, body: Reward, **_) -> None:
    data.add_reward(conn, body)


@get(pattern="/rewards")
def list_rewards(conn: DBConnection, **_) -> dict:
    return {"rewards": data.list_rewards(conn)}


@post(
    pattern="/customers/{customer_id}/earn",
    path_schema=CustomerRequest,
    body_schema=Purchase
)
def earn(conn: DBConnection, path_params: CustomerRequest, body: Purchase, **_) -> None:
    data.earn(conn, path_params.customer_id, body)


@post(
    pattern="/customers/{customer_id}/redeem/{reward_id}",
    path_schema=RedeemRequest,
    body_schema=OptionalTimestamp,
)
def redeem(conn: DBConnection, path_params: RedeemRequest, body: OptionalTimestamp, **_) -> None:
    data.redeem(conn, path_params.customer_id, path_params.reward_id, body.timestamp)



@get(
    pattern="/customers/{customer_id}/points",
    path_schema=CustomerRequest,
    query_schema=OptionalTimestamp
)
def list_points(
    conn: DBConnection,
    path_params: CustomerRequest,
    query_params: OptionalTimestamp,
    **_,
) -> BalanceInfo:
    return data.balance(conn, path_params.customer_id, query_params.timestamp)


@post(
    pattern="/customers/{customer_id}/refund/{transaction_id}",
    path_schema=RefundRequestPath,
    body_schema=RefundRequestBody,
)
def refund(
    conn: DBConnection,
    path_params: RefundRequestPath,
    body: RefundRequestBody,
    **_,
) -> None:
    data.refund(
        conn,
        path_params.customer_id,
        path_params.transaction_id,
        body.amount,
        body.timestamp
    )
