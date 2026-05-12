from datetime import datetime, timedelta, timezone
from decimal import Decimal
from enum import StrEnum, auto
import logging

from pydantic import BaseModel, Field, TypeAdapter
from typing import Annotated
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_random_exponential

from loyalty import sql_client
from loyalty.exceptions import BadRequest, Conflict, NotFound
from loyalty.sql_client import DBConnection

log = logging.getLogger("loyalty.server")

_PURCHASES = "public.purchases"
_REWARDS = "public.rewards"


class _ConflictError(Exception):
    pass


class Purchase(BaseModel):
    transaction_id: str
    price: Annotated[Decimal, Field(ge=0)]
    timestamp: datetime = Field(default_factory=lambda: datetime.now(tz=timezone.utc))
    available: Annotated[Decimal, Field(ge=0)] = None  # type: ignore[assignment]

    def model_post_init(self, __context: object) -> None:
        if self.available is None:
            object.__setattr__(self, "available", self.price)


class Reward(BaseModel):
    reward_id: str
    display_name: str
    points: Annotated[Decimal, Field(ge=0)]


class LoyaltyTier(StrEnum):
    silver = auto()
    gold = auto()
    platinum = auto()

    def threshold(self) -> Decimal:
        return {
            LoyaltyTier.silver: Decimal("100"),
            LoyaltyTier.gold: Decimal("500"),
            LoyaltyTier.platinum: Decimal("1000"),
        }[self]


class BalanceInfo(BaseModel):
    points: Decimal
    loyalty_tier: LoyaltyTier | None = None
    loyalty_tier_expiration: datetime | None = None


def _get_purchase(conn: DBConnection, customer_id: str, transaction_id: str) -> Purchase:
    q = f"""
    SELECT *
    FROM {_PURCHASES}
    WHERE customer_id = %(customer_id)s
    AND transaction_id = %(transaction_id)s
    """
    results = sql_client.execute(
        conn, q, customer_id=customer_id, transaction_id=transaction_id
    ).rows
    if not results:
        raise NotFound(f"purchase {transaction_id} not found")
    return Purchase.model_validate(results[0]
)


def _get_purchases(
    conn: DBConnection,
    customer_id: str,
    timestamp: datetime
) -> list[Purchase]:
    q = f"""
    SELECT *
    FROM {_PURCHASES}
    WHERE customer_id = %(customer_id)s
    AND timestamp >= %(threshold)s
    ORDER BY timestamp ASC
    """
    params = dict(customer_id=customer_id, threshold=timestamp - timedelta(days=365))
    results = sql_client.execute(conn, q, **params).rows
    return TypeAdapter(list[Purchase]).validate_python(results)


def _get_reward(conn: DBConnection, reward_id: str) -> Reward:
    q = f"SELECT * FROM {_REWARDS} WHERE reward_id = %(reward_id)s"
    results = sql_client.execute(conn, q, reward_id=reward_id).rows
    if not results:
        raise NotFound(f"reward {reward_id} not found")
    return Reward.model_validate(results[0])


def _claim(
    conn: DBConnection,
    customer_id: str,
    timestamp: datetime,
    amount: Decimal,
    allow_partial: bool = False,
) -> None:
    available = _get_purchases(conn, customer_id, timestamp)
    for p in available:
        claimed = min(p.available, amount)
        q = f"""
        UPDATE {_PURCHASES}
        SET available = available - %(claimed)s
        WHERE customer_id = %(customer_id)s
        AND transaction_id = %(transaction_id)s
        AND available = %(available)s
        """
        result = sql_client.execute(
            conn,
            q,
            customer_id=customer_id,
            transaction_id=p.transaction_id,
            claimed=claimed,
            available=p.available,
        )
        if result.row_count == 0:
            raise _ConflictError("concurrent redemption detected")
        amount -= claimed
        if amount == 0:
            break
    if amount > 0 and not allow_partial:
        raise BadRequest("insufficient points for redemption")
        

def initialize(conn: DBConnection) -> None:
    log.info("initializing database schema...")
    q = f"""
    CREATE TABLE IF NOT EXISTS {_PURCHASES} (
        customer_id TEXT NOT NULL,
        transaction_id TEXT NOT NULL,
        price NUMERIC NOT NULL,
        timestamp TIMESTAMPTZ NOT NULL,
        available NUMERIC NOT NULL,
        PRIMARY KEY (customer_id, transaction_id)
    )
    """
    sql_client.execute(conn, q)

    q = f"""
    CREATE TABLE IF NOT EXISTS {_REWARDS} (
        reward_id TEXT PRIMARY KEY,
        display_name TEXT NOT NULL,
        points NUMERIC NOT NULL
    )
    """
    sql_client.execute(conn, q)


def add_reward(conn: DBConnection, reward: Reward) -> None:
    q = f"""
    INSERT INTO {_REWARDS} (reward_id, display_name, points)
    VALUES (%(reward_id)s, %(display_name)s, %(points)s)
    ON CONFLICT (reward_id) DO UPDATE
    SET display_name = EXCLUDED.display_name,
        points = EXCLUDED.points
    """
    sql_client.execute(conn, q, **reward.model_dump(mode="json"))


def list_rewards(conn: DBConnection) -> list[Reward]:
    q = f"SELECT * FROM {_REWARDS} ORDER BY display_name ASC"
    results = sql_client.execute(conn, q).rows
    return TypeAdapter(list[Reward]).validate_python(results)


def earn(conn: DBConnection, customer_id: str, purchase: Purchase) -> None:
    q = f"""
    INSERT INTO {_PURCHASES} (customer_id, transaction_id, price, timestamp, available)
    VALUES (%(customer_id)s, %(transaction_id)s, %(price)s, %(timestamp)s, %(price)s)
    ON CONFLICT (customer_id, transaction_id) DO NOTHING
    """
    results = sql_client.execute(
        conn, q, customer_id=customer_id, **purchase.model_dump(mode="json")
    )
    if results.row_count == 0:
        log.warning(f"purchase {purchase.transaction_id} already exists")


def redeem(conn: DBConnection, customer_id: str, reward_id: str, timestamp: datetime) -> None:
    reward = _get_reward(conn, reward_id)

    @retry(
        retry=retry_if_exception_type(_ConflictError),
        stop=stop_after_attempt(5),
        wait=wait_random_exponential(multiplier=0.1, max=2),
        reraise=True,
    )
    def _redeem() -> None:
        with sql_client.transaction(conn):
            _claim(conn, customer_id, timestamp, reward.points)

    reward = _get_reward(conn, reward_id)
    try:
        _redeem()
    except _ConflictError:
        raise Conflict("concurrent modification detected, please retry")


def balance(conn: DBConnection, customer_id: str, timestamp: datetime) -> BalanceInfo:
    purchases = _get_purchases(conn, customer_id, timestamp)
    points = sum(p.available for p in purchases)
    total_price = sum(p.price for p in purchases)

    tier = None
    for t in reversed(LoyaltyTier):
        if total_price >= t.threshold():
            tier = t
            break

    expiration = None
    if tier is not None:
        running = total_price
        for p in purchases:  # oldest first
            running -= p.price
            if running < tier.threshold():
                expiration = p.timestamp + timedelta(days=365)
                break

    return BalanceInfo(points=points, loyalty_tier=tier, loyalty_tier_expiration=expiration)


def refund(
    conn: DBConnection,
    customer_id: str,
    transaction_id: str,
    amount: Decimal,
    timestamp: datetime,
) -> None:
    @retry(
        retry=retry_if_exception_type(_ConflictError),
        stop=stop_after_attempt(5),
        wait=wait_random_exponential(multiplier=0.1, max=2),
        reraise=True,
    )
    def _refund() -> None:
        purchase = _get_purchase(conn, customer_id, transaction_id)
        if purchase.timestamp < timestamp - timedelta(days=365):
            raise BadRequest("refund period has expired for this purchase")
        if amount > purchase.price:
            raise BadRequest("refund amount exceeds total purchase price")
        with sql_client.transaction(conn):
            claim = min(purchase.available, amount)
            q = f"""
            UPDATE {_PURCHASES}
            SET price = price - %(amount)s,
                available = available - %(claim)s
            WHERE customer_id = %(customer_id)s
            AND transaction_id = %(transaction_id)s
            AND price = %(price)s
            AND available = %(available)s
            """
            results = sql_client.execute(
                conn,
                q,
                customer_id=customer_id,
                transaction_id=transaction_id,
                amount=amount,
                claim=claim,
                price=purchase.price,
                available=purchase.available,
            )
            if results.row_count == 0:
                raise _ConflictError("concurrent refund detected, please retry")
            if claim < amount:
                _claim(conn, customer_id, timestamp, amount - claim, allow_partial=True)

    try:
        _refund()
    except _ConflictError:
        raise Conflict("concurrent modification detected, please retry")
