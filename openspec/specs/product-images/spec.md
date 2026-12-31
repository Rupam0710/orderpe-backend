# product-images Specification

## Purpose

Lets sellers upload a main photo and up to five extra photos for each product, stored and served by the app, and removes the file when the product no longer uses it.

## Requirements

### Requirement: Sellers can upload a product image
The system SHALL accept a JPEG, PNG, WebP or AVIF file of at most 1 MB as the raw request body for a product of the caller's tenant, store it under the app's media folder with a random name and an extension taken from the file's own bytes, and set the product's `image_url` to its public URL.

#### Scenario: PNG upload
- **WHEN** a staff member uploads a PNG for their product
- **THEN** the product's `image_url` is `{APP_PUBLIC_URL}/media/products/<random>.png` and that URL serves the file

#### Scenario: Not an image
- **WHEN** the body's bytes are not JPEG, PNG, WebP or AVIF, whatever the Content-Type says
- **THEN** the response is 415 and nothing is stored

#### Scenario: Too large
- **WHEN** the body is over 1 MB
- **THEN** the response is 413

#### Scenario: Another tenant's product
- **WHEN** the product id belongs to another tenant
- **THEN** the response is 404

### Requirement: Stored images are removed with their product's link
The system SHALL delete a stored image file when the product's image is replaced, cleared, changed by a product update, or the product is deleted, and SHALL delete a product's extra photos when the product is deleted. An uploaded image URL SHALL be accepted back unchanged by a full product update.

#### Scenario: Replace
- **WHEN** a second image is uploaded for the same product
- **THEN** the first file is gone

#### Scenario: Save the form unchanged
- **WHEN** the product is updated with the same uploaded `image_url` (http in dev)
- **THEN** the update succeeds and the file stays

#### Scenario: Public address changed
- **WHEN** `APP_PUBLIC_URL` changes after an upload
- **THEN** the product's `image_url` uses the new address and the image still loads

### Requirement: Sellers can add extra product photos
The system SHALL let a seller add up to five extra photos to a product of their tenant, after the main one, with the same body rules as the main upload (raw JPEG, PNG, WebP or AVIF bytes, at most 1 MB). The product SHALL list every photo in `images`, the main photo first, and SHALL let the seller remove one extra photo by its file name, deleting its file.

#### Scenario: Add a photo
- **WHEN** a staff member posts a JPEG to `/api/products/{id}/images` for their product
- **THEN** the product's `images` ends with `{APP_PUBLIC_URL}/media/products/<random>.jpg`, that URL serves the file, and `image_url` is unchanged

#### Scenario: Sixth extra photo
- **WHEN** a product already has five extra photos and another is posted
- **THEN** the response is 409 and nothing is stored

#### Scenario: Not an image
- **WHEN** the posted bytes are not JPEG, PNG, WebP or AVIF
- **THEN** the response is 415 and nothing is stored

#### Scenario: Remove a photo
- **WHEN** a staff member deletes `/api/products/{id}/images/{name}` for an extra photo of their product
- **THEN** the photo is gone from `images` and its file is deleted

#### Scenario: Unknown photo
- **WHEN** `{name}` is not one of the product's extra photos, including the main photo
- **THEN** the response is 404

#### Scenario: Another tenant's product
- **WHEN** the product id belongs to another tenant
- **THEN** the response is 404

#### Scenario: Delete the product
- **WHEN** a product with extra photos is deleted
- **THEN** the extra photo files are deleted too
