from enum import Enum


class PIICategory(str, Enum):
    EMAIL = "email"
    PHONE = "phone"
    NATIONAL_ID = "national_id"
    PASSPORT = "passport"
    CREDIT_CARD = "credit_card"
    IBAN = "iban"
    IP_ADDRESS = "ip_address"
    PERSON_NAME = "person_name"
    DATE_OF_BIRTH = "date_of_birth"
    ADDRESS = "address"

    @classmethod
    def parse(cls, value: str | None) -> "PIICategory | None":
        if not value:
            return None
        try:
            return cls(value.strip().lower())
        except ValueError:
            return None
