"""Pydantic v2 contracts for inbound real estate deal packets."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from real_estate_deal_desk_mcp.models.enums import DealType, normalize_identifier


class SellerDisclosure(BaseModel):
    """Structured seller disclosure metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    water_intrusion_reported: bool = False
    foundation_defects_reported: bool = False
    roof_age_years: float = Field(default=0.0, ge=0.0)
    unpermitted_work_reported: bool = False
    notes: str = ""


class HomeInspection(BaseModel):
    """Structured home inspection findings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    water_intrusion_found: bool = False
    foundation_defects_found: bool = False
    estimated_roof_age_years: float = Field(default=0.0, ge=0.0)
    unpermitted_work_found: bool = False
    notes: str = ""


class HOABylaws(BaseModel):
    """Structured HOA bylaws metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rental_ban: bool = False
    short_term_rental_ban: bool = False
    special_assessment_pending: bool = False
    notes: str = ""


class PropertyComp(BaseModel):
    """Comparable property sale record."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    comp_address: str
    sale_price: float = Field(gt=0.0)
    cap_rate: float | None = Field(default=None, ge=0.0)
    distance_miles: float = Field(default=0.0, ge=0.0)

    @field_validator("comp_address")
    @classmethod
    def _normalize_address(cls, value: str) -> str:
        return normalize_identifier(value)


class DealPacket(BaseModel):
    """Inbound real estate deal packet for underwriting, RAG, and audit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    deal_id: str = Field(min_length=1)
    property_address: str = Field(min_length=1)
    purchase_price: float = Field(gt=0.0)
    noi: float
    annual_pre_tax_cash_flow: float
    total_cash_invested: float = Field(gt=0.0)
    monthly_piti: float = Field(ge=0.0)
    monthly_hoa: float = Field(default=0.0, ge=0.0)
    fema_flood_zone: str = "X"
    deal_type: DealType = "investment"
    seller_id: str = ""
    buyer_id: str = ""
    seller_disclosure: SellerDisclosure = Field(default_factory=SellerDisclosure)
    home_inspection: HomeInspection = Field(default_factory=HomeInspection)
    hoa_bylaws: HOABylaws = Field(default_factory=HOABylaws)
    rent_roll: dict[str, float] = Field(default_factory=dict)
    property_comps: list[PropertyComp] = Field(default_factory=list)

    @field_validator("deal_id", "property_address", "seller_id", "buyer_id")
    @classmethod
    def _normalize_text_id(cls, value: str) -> str:
        return normalize_identifier(value)

    @field_validator("fema_flood_zone")
    @classmethod
    def _normalize_flood_zone(cls, value: str) -> str:
        return normalize_identifier(value).upper()
