from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError


class CorreosNotConfiguredError(BusinessRuleViolationError):
    pass


class CorreosShipmentError(DomainValidationError):
    pass


class CorreosShipmentNotFoundError(EntityNotFoundError):
    pass
