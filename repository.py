from typing import Optional

from sqlalchemy.orm import Session

from app.plugins.correos.models import CorreosShipmentORM


class CorreosShipmentRepository:
    def __init__(self, db: Session):
        self.db = db

    def for_order(self, order_id: int) -> Optional[CorreosShipmentORM]:
        return self.db.query(CorreosShipmentORM).filter(CorreosShipmentORM.order_id == order_id).first()

    def add(self, shipment: CorreosShipmentORM) -> CorreosShipmentORM:
        self.db.add(shipment)
        return shipment

    def delete(self, shipment: CorreosShipmentORM) -> None:
        self.db.delete(shipment)

    def commit(self) -> None:
        self.db.commit()
