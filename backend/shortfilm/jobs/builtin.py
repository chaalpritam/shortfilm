"""Built-in jobs. ``demo.countdown`` exercises the whole job path without any provider."""

import asyncio
import json

from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.models import AssetKind


def _demo_estimate(params: dict, _project=None, _session=None) -> float:
    return float(params.get("simulated_cost_usd", 0.0))


@job_handler(
    "demo.countdown",
    title="Demo countdown",
    description="Counts down, reports progress, records a simulated cost and saves a JSON asset.",
    estimate=_demo_estimate,
)
async def demo_countdown(ctx: JobContext, params: dict) -> dict:
    steps = max(1, min(int(params.get("steps", 5)), 100))
    delay = max(0.0, min(float(params.get("delay_s", 0.5)), 10.0))
    for i in range(steps):
        ctx.progress(i / steps, f"Step {i + 1} of {steps}")
        await asyncio.sleep(delay)
    if params.get("fail"):
        raise RuntimeError("Demo failure requested")

    cost = _demo_estimate(params, None)
    if cost:
        ctx.record_cost("demo", cost, description="Simulated provider charge")

    out = ctx.workdir / "result.json"
    out.write_text(json.dumps({"steps": steps}, indent=2))
    asset = ctx.add_asset(
        AssetKind.other, out, slot="demo", provider="demo", params=params, cost_usd=cost
    )
    return {"asset_id": asset.id}
