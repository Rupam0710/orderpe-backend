import re
import uuid
from urllib.parse import urlparse
from decimal import Decimal
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DB

from app.catalog import CODE_RE, MEDIA_PATH, RESERVED_CODES, product_out, tenant_phone, to_paise, visible_products
from app.config import settings
from app.db import get_db
from app.models import Product, User
from app.security import current_user, owned

router = APIRouter(prefix="/api/products", tags=["catalog"])

STORED = re.compile(re.escape(MEDIA_PATH) + r"[0-9a-f]{32}\.(jpg|png|webp|avif)")  # what image_url holds for an upload


def stored_path(url: str | None) -> str | None:
    """The upload path a URL points at, on any host (the form echoes the URL it was given, maybe from an older host)."""
    path = urlparse(url).path if url else ""
    return path if STORED.fullmatch(path) else None


def sniff(data: bytes) -> str | None:
    """Extension from the file's own bytes; the client's Content-Type is never trusted, and SVG never passes."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis"):
        return "avif"
    return None


MAX_MORE = 5  # a main photo plus five more


def store_image(data: bytes) -> str:
    """Write an uploaded image under the media folder and return its stored path."""
    ext = sniff(data)
    if ext is None:
        raise HTTPException(415, "Send a JPEG, PNG, WebP or AVIF image")
    folder = Path(settings.media_dir) / "products"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    (folder / name).write_bytes(data)
    return MEDIA_PATH + name


def drop_image(stored: str | None) -> None:
    """Delete a file this app stored. Seller-supplied https links are left alone."""
    if stored and STORED.fullmatch(stored):
        (Path(settings.media_dir) / "products" / stored.rsplit("/", 1)[1]).unlink(missing_ok=True)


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
        if v and not (v.startswith("https://") or stored_path(v)):  # own uploads are http in dev
            raise ValueError("must be an https URL")
        return v or None


def save(db: DB, product: Product, body: ProductIn) -> None:
    old, new = product.image_url, body.image_url
    if path := stored_path(new):
        if path != old:  # else one product could adopt (and later delete) another product's stored file
            raise HTTPException(422, {"field": "image_url", "message": "Upload the image instead of linking a stored one"})
        new = old
    for k, v in body.model_dump(exclude={"price", "image_url"}).items():
        setattr(product, k, v)
    product.image_url = new
    product.price_paise = to_paise(body.price)
    db.add(product)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, {"field": "code", "message": f"Code {body.code} is already used by another product"})
    if old != new:
        drop_image(old)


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


@router.put("/{product_id}/image")
def upload_image(product_id: int, data: bytes = Body(b"", media_type="image/jpeg"), user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    """Raw JPEG, PNG, WebP or AVIF bytes as the body, at most 1 MB (the app-wide body cap): downsize photos before upload."""
    product = owned(db, Product, product_id, user.tenant_id)
    new = store_image(data)
    old, product.image_url = product.image_url, new
    db.commit()
    drop_image(old)
    return product_out(product, tenant_phone(db, user.tenant_id))


@router.post("/{product_id}/images")
def add_image(product_id: int, data: bytes = Body(b"", media_type="image/jpeg"), user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    """Add one more photo after the main one (same body rules as PUT /image); at most 5 extras."""
    product = owned(db, Product, product_id, user.tenant_id)
    if len(product.more_images) >= MAX_MORE:
        raise HTTPException(409, f"A product can have a main photo and {MAX_MORE} more")
    product.more_images = [*product.more_images, store_image(data)]  # new list: JSON columns don't track in-place edits
    db.commit()
    return product_out(product, tenant_phone(db, user.tenant_id))


@router.delete("/{product_id}/images/{name}")
def remove_image(product_id: int, name: str, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    """Remove an extra photo by its file name (the last part of its URL). The main photo goes through DELETE /image."""
    product = owned(db, Product, product_id, user.tenant_id)
    path = MEDIA_PATH + name
    if path not in product.more_images:
        raise HTTPException(404, "No such photo")
    product.more_images = [u for u in product.more_images if u != path]
    db.commit()
    drop_image(path)
    return product_out(product, tenant_phone(db, user.tenant_id))


@router.delete("/{product_id}/image")
def clear_image(product_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    product = owned(db, Product, product_id, user.tenant_id)
    old, product.image_url = product.image_url, None
    db.commit()
    drop_image(old)
    return product_out(product, tenant_phone(db, user.tenant_id))


@router.delete("/{product_id}", status_code=204)
def delete_product(product_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)) -> None:
    product = owned(db, Product, product_id, user.tenant_id)
    old = [product.image_url, *product.more_images]
    db.delete(product)  # order lines keep their snapshot (product_id -> NULL)
    db.commit()
    for u in old:
        drop_image(u)
