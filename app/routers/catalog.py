from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DB

from app.catalog import CODE_RE, RESERVED_CODES, product_out, tenant_phone, to_paise, visible_products
from app.db import get_db
from app.models import Product, User
from app.security import current_user, owned

router = APIRouter(prefix="/api/products", tags=["catalog"])


class ProductIn(BaseModel):
    code: str
    name: str = Field(min_length=1, max_length=200)
    price: Decimal = Field(gt=0, le=1_000_000, description="Rupees, up to 2 decimals")
    description: str | None = None
    image_url: str | None = None
    options: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=20, description="Variant choices, e.g. sizes")
    hidden: bool = False
    sold_out: bool = False

    @field_validator("code")
    @classmethod
    def _code(cls, v: str) -> str:
        v = v.strip()
        if not CODE_RE.match(v):
            raise ValueError("letters and digits only, 1-20 characters")
        if v.lower() in RESERVED_CODES:
            raise ValueError(f"{v} is reserved for the bot, pick another code")
        return v

    @field_validator("options")
    @classmethod
    def _options(cls, v: list[str]) -> list[str]:
        return [o.strip() for o in v if o.strip()]

    @field_validator("image_url")
    @classmethod
    def _image(cls, v: str | None) -> str | None:
        if v and not v.startswith("https://"):
            raise ValueError("must be an https URL")
        return v or None


def save(db: DB, product: Product, body: ProductIn) -> None:
    for k, v in body.model_dump(exclude={"price"}).items():
        setattr(product, k, v)
    product.price_paise = to_paise(body.price)
    db.add(product)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, {"field": "code", "message": f"Code {body.code} is already used by another product"})


@router.get("")
def list_products(include_hidden: bool = True, user: User = Depends(current_user), db: DB = Depends(get_db)) -> list[dict]:
    phone = tenant_phone(db, user.tenant_id)
    return [product_out(p, phone) for p in visible_products(db, user.tenant_id, include_hidden)]


@router.post("", status_code=201)
def create_product(body: ProductIn, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    product = Product(tenant_id=user.tenant_id)
    save(db, product, body)
    return product_out(product, tenant_phone(db, user.tenant_id))


@router.get("/{product_id}")
def get_product(product_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    return product_out(owned(db, Product, product_id, user.tenant_id), tenant_phone(db, user.tenant_id))


@router.put("/{product_id}")
def update_product(product_id: int, body: ProductIn, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    product = owned(db, Product, product_id, user.tenant_id)
    save(db, product, body)
    return product_out(product, tenant_phone(db, user.tenant_id))


class SoldOutIn(BaseModel):
    sold_out: bool


@router.patch("/{product_id}/sold-out")
def set_sold_out(product_id: int, body: SoldOutIn, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    product = owned(db, Product, product_id, user.tenant_id)
    product.sold_out = body.sold_out
    db.commit()
    return product_out(product, tenant_phone(db, user.tenant_id))


@router.delete("/{product_id}", status_code=204)
def delete_product(product_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)) -> None:
    db.delete(owned(db, Product, product_id, user.tenant_id))  # order lines keep their snapshot (product_id -> NULL)
    db.commit()
