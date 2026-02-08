from __future__ import annotations

from pydantic import BaseModel, Field


class StartCallRequest(BaseModel):
    phone_number: str = Field(..., description="E.164 phone number")
    client_name: str = Field(..., description="Client config name")
    customer_name: str = Field("there", description="Customer name for greeting")