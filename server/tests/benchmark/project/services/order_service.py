"""
OrderService — creacion, consulta y gestion del ciclo de vida de ordenes.

FEATURES INCOMPLETAS (para benchmark):
  1. process_refund: no implementado (raise NotImplementedError).
     Debe cambiar el status a REFUNDED, registrar los items devueltos
     y llamar a inventory.release_reservation para cada item devuelto.

  2. get_orders_by_status: filtra por status correctamente,
     pero ignora el parametro `user_id` cuando se proporciona.
"""
from decimal import Decimal
from typing import Optional

from ..models.order import Order, OrderItem, OrderStatus
from ..models.user import User
from .inventory import InventoryService
from .pricing import PricingService


class OrderService:
    def __init__(self, inventory: InventoryService):
        self._orders: dict[str, Order] = {}
        self._inventory = inventory

    # ── Create ────────────────────────────────────────────────────────────

    def create_order(self, user: User, items: list[dict],
                     shipping_address_id: Optional[str] = None,
                     payment_method_id: Optional[str] = None,
                     coupon_discount: Decimal = Decimal("0"),
                     notes: str = "") -> Order:
        """
        items: [{"product_id": str, "quantity": int, "unit_price": Decimal, "discount_pct": Decimal}]
        """
        order_items = []
        for item_data in items:
            product = self._inventory.get_product(item_data["product_id"])
            if product is None:
                raise ValueError(f"Product not found: {item_data['product_id']}")
            reserved = self._inventory.reserve_stock(item_data["product_id"], item_data["quantity"])
            if not reserved:
                raise ValueError(f"Insufficient stock for product: {product.name}")
            order_items.append(OrderItem(
                product_id=item_data["product_id"],
                product_name=product.name,
                quantity=item_data["quantity"],
                unit_price=item_data["unit_price"],
                discount_pct=item_data.get("discount_pct", Decimal("0")),
            ))

        order = Order(
            user_id=user.id,
            items=order_items,
            shipping_address_id=shipping_address_id,
            payment_method_id=payment_method_id,
            discount_amount=coupon_discount,
            notes=notes,
        )
        self._orders[order.id] = order
        return order

    # ── Read ──────────────────────────────────────────────────────────────

    def get_order(self, order_id: str) -> Optional[Order]:
        return self._orders.get(order_id)

    def get_user_orders(self, user_id: str) -> list[Order]:
        return [o for o in self._orders.values() if o.user_id == user_id]

    def get_orders_by_status(self, status: OrderStatus,
                             user_id: Optional[str] = None) -> list[Order]:
        """
        Returns orders with the given status.
        BUG: user_id parameter is accepted but never used to filter results.
        """
        # WRONG: ignores user_id filter
        return [o for o in self._orders.values() if o.status == status]

    # ── Lifecycle ─────────────────────────────────────────────────────────

    def confirm_order(self, order_id: str) -> bool:
        order = self._orders.get(order_id)
        if order is None or order.status != OrderStatus.PENDING:
            return False
        for item in order.items:
            self._inventory.commit_sale(item.product_id, item.quantity)
        order.status = OrderStatus.CONFIRMED
        return True

    def ship_order(self, order_id: str) -> bool:
        order = self._orders.get(order_id)
        if order is None or order.status != OrderStatus.CONFIRMED:
            return False
        order.status = OrderStatus.SHIPPED
        return True

    def deliver_order(self, order_id: str) -> bool:
        order = self._orders.get(order_id)
        if order is None or order.status != OrderStatus.SHIPPED:
            return False
        order.status = OrderStatus.DELIVERED
        return True

    def cancel_order(self, order_id: str) -> bool:
        order = self._orders.get(order_id)
        if order is None or not order.can_be_cancelled():
            return False
        for item in order.items:
            self._inventory.release_reservation(item.product_id, item.quantity)
        order.status = OrderStatus.CANCELLED
        return True

    def process_refund(self, order_id: str,
                       items_to_refund: Optional[list[dict]] = None) -> bool:
        """
        Process a full or partial refund.

        items_to_refund: list of {"product_id": str, "quantity": int}.
                         None means full refund of all items.

        Should:
          1. Validate order exists and can be refunded.
          2. Change status to REFUNDED (full) or keep DELIVERED (partial).
          3. Restock the returned items via inventory.restock().
          4. Return True on success.

        FEATURE NOT IMPLEMENTED:
        """
        raise NotImplementedError(
            "process_refund is not yet implemented. "
            "Implement it to handle full and partial refunds, "
            "updating inventory and order status accordingly."
        )

    # ── Stats ─────────────────────────────────────────────────────────────

    def get_revenue(self, user_id: Optional[str] = None) -> Decimal:
        orders = self.get_user_orders(user_id) if user_id else list(self._orders.values())
        delivered = [o for o in orders if o.status == OrderStatus.DELIVERED]
        return sum(o.total for o in delivered)

    def get_order_stats(self) -> dict:
        total = len(self._orders)
        by_status = {}
        for status in OrderStatus:
            count = sum(1 for o in self._orders.values() if o.status == status)
            if count:
                by_status[status.value] = count
        return {"total_orders": total, "by_status": by_status,
                "total_revenue": str(self.get_revenue())}
