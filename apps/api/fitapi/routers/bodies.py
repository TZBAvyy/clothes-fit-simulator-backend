from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from fitapi.db import Body, Fit
from fitapi.deps import FitsDep, SessionDep
from fitapi.schemas import BodyIn, BodyOut, PresetOut
from fitapi.services import get_or_404, to_dicts
from fitcore.bodies import load_presets, resolve_body

router = APIRouter(prefix="/v1", tags=["bodies"])


@router.get("/body-presets", response_model=list[PresetOut])
def list_presets() -> Any:
    return [
        {
            **preset,
            "ranges": {n: {"minimum": low, "maximum": high} for n, (low, high) in preset["ranges"].items()},
        }
        for preset in load_presets()["presets"]
    ]


@router.post("/bodies", status_code=201, response_model=BodyOut)
def create_body(body: BodyIn, session: SessionDep) -> Any:
    """Create a body. Measurements left out come from the preset and are marked as such."""
    overrides = body.model_dump(exclude={"preset_id"}, exclude_none=True)
    record = Body(preset_id=body.preset_id, measurements=to_dicts(resolve_body(body.preset_id, overrides)))
    session.add(record)
    session.commit()
    return record


@router.get("/bodies/{body_id}", response_model=BodyOut)
def read_body(body_id: str, session: SessionDep) -> Any:
    return get_or_404(session, Body, body_id, "body")


@router.delete("/bodies/{body_id}", status_code=204)
def delete_body(body_id: str, session: SessionDep, fits: FitsDep) -> None:
    """Delete the body and every fit made with it, including the mannequin mesh."""
    record = get_or_404(session, Body, body_id, "body")
    for fit in session.scalars(select(Fit).where(Fit.body_id == body_id)).all():
        fits.delete(fit)
    session.delete(record)
    session.commit()
