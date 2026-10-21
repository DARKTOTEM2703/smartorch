from dataclasses import dataclass, field
from typing import Optional
import uuid


@dataclass
class Address:
    street: str
    city: str
    state: str
    zip_code: str
    country: str = "MX"
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    is_default: bool = False

    def full_address(self) -> str:
        return f"{self.street}, {self.city}, {self.state} {self.zip_code}, {self.country}"


@dataclass
class PaymentMethod:
    type: str  # "card" | "paypal" | "transfer"
    last_four: Optional[str] = None
    email: Optional[str] = None
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    is_default: bool = False
    is_active: bool = True

    def display_name(self) -> str:
        if self.type == "card" and self.last_four:
            return f"Tarjeta ****{self.last_four}"
        if self.type == "paypal" and self.email:
            return f"PayPal ({self.email})"
        return self.type.title()


@dataclass
class User:
    email: str
    name: str
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    addresses: list = field(default_factory=list)
    payment_methods: list = field(default_factory=list)
    is_active: bool = True
    loyalty_points: int = 0

    def default_address(self) -> Optional[Address]:
        return next((a for a in self.addresses if a.is_default), None)

    def default_payment(self) -> Optional[PaymentMethod]:
        return next((p for p in self.payment_methods if p.is_default and p.is_active), None)

    def add_address(self, address: Address) -> None:
        if address.is_default:
            for a in self.addresses:
                a.is_default = False
        self.addresses.append(address)

    def add_payment_method(self, method: PaymentMethod) -> None:
        if method.is_default:
            for m in self.payment_methods:
                m.is_default = False
        self.payment_methods.append(method)
