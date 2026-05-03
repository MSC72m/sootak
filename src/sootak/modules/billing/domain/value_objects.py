"""Domain value objects for billing module."""

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class CreditAmount:
    """Value object representing a credit amount with validation."""

    value: int

    def __post_init__(self) -> None:
        """Validate credit amount."""
        if self.value < 0:
            raise ValueError(f"Credit amount cannot be negative: {self.value}")
        if self.value > 1_000_000:
            raise ValueError(f"Credit amount exceeds maximum: {self.value}")

    def __add__(self, other: "CreditAmount") -> "CreditAmount":
        """Add two credit amounts."""
        return CreditAmount(self.value + other.value)

    def __sub__(self, other: "CreditAmount") -> "CreditAmount":
        """Subtract two credit amounts."""
        return CreditAmount(self.value - other.value)

    def __lt__(self, other: "CreditAmount") -> bool:
        """Compare credit amounts."""
        return self.value < other.value

    def __le__(self, other: "CreditAmount") -> bool:
        """Compare credit amounts."""
        return self.value <= other.value

    def __gt__(self, other: "CreditAmount") -> bool:
        """Compare credit amounts."""
        return self.value > other.value

    def __ge__(self, other: "CreditAmount") -> bool:
        """Compare credit amounts."""
        return self.value >= other.value


@dataclass(frozen=True)
class Price:
    """Value object representing a price with currency."""

    amount: int  # Amount in smallest currency unit (e.g., Toman)
    currency_code: str = "IRT"  # Iranian Toman

    def __post_init__(self) -> None:
        """Validate price."""
        if self.amount < 0:
            raise ValueError(f"Price amount cannot be negative: {self.amount}")
        if not self.currency_code:
            raise ValueError("Currency code is required")
        if len(self.currency_code) != 3:
            raise ValueError(f"Invalid currency code: {self.currency_code}")


@dataclass(frozen=True)
class ExpirationPolicy:
    """Value object representing credit expiration policy."""

    duration: timedelta | None
    never_expire: bool = False

    def __post_init__(self) -> None:
        """Validate expiration policy."""
        if self.never_expire and self.duration is not None:
            raise ValueError("Cannot have both never_expire=True and a duration")
        if not self.never_expire and self.duration is None:
            raise ValueError("Must specify either never_expire=True or a duration")
        if self.duration is not None and self.duration.total_seconds() <= 0:
            raise ValueError(f"Duration must be positive: {self.duration}")
